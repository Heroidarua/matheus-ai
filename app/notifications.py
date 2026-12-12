"""Central de notificações Web Push da ADA-M.

Rotas isoladas para inscrições de dispositivos, avisos e administração.
Requer PostgreSQL, pywebpush e configuração explícita de credenciais.
"""
from __future__ import annotations

import asyncio
import hmac
import json
import os
import re
import secrets
import time
from datetime import datetime, timezone
from typing import Any
from urllib.parse import urlparse

import psycopg
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

router = APIRouter(tags=["ADA-M Notifications"])
STATIC_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "static")
_ADMIN_PASSWORD = os.getenv("ADA_ADMIN_PASSWORD", "").strip()
_VAPID_PRIVATE = os.getenv("VAPID_PRIVATE_KEY", "").strip()
_VAPID_PUBLIC = os.getenv("VAPID_PUBLIC_KEY", "").strip()
_VAPID_EMAIL = os.getenv("VAPID_CLAIMS_EMAIL", "mailto:admin@o00o.com.br").strip()
_LOGIN_ATTEMPTS: dict[str, list[float]] = {}
_ALLOWED_PUSH_HOSTS = (
    "fcm.googleapis.com",
    "updates.push.services.mozilla.com",
    "push.services.mozilla.com",
    "web.push.apple.com",
)


class PushSubscription(BaseModel):
    endpoint: str = Field(min_length=20, max_length=2048)
    keys: dict[str, str]


class AnnouncementCreate(BaseModel):
    title: str = Field(min_length=2, max_length=100)
    body: str = Field(min_length=2, max_length=500)
    url: str = Field(default="/", max_length=500)
    kind: str = Field(default="info", pattern="^(info|maintenance|update|important)$")

class ChatBroadcastCreate(BaseModel):
    title: str = Field(min_length=2, max_length=100)
    body: str = Field(min_length=2, max_length=2000)
    kind: str = Field(default="info", pattern="^(info|maintenance|update|important)$")


def _database():
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        raise HTTPException(status_code=503, detail="Banco de dados persistente não configurado.")
    try:
        return psycopg.connect(url, connect_timeout=5)
    except Exception as exc:
        print(f"ADA-M notifications database unavailable ({type(exc).__name__})")
        raise HTTPException(status_code=503, detail="Banco de dados de notificações indisponível.") from exc


def _ensure(cur) -> None:
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_push_subscriptions (
            id BIGSERIAL PRIMARY KEY,
            owner_id TEXT NOT NULL,
            endpoint TEXT NOT NULL UNIQUE,
            p256dh TEXT NOT NULL,
            auth TEXT NOT NULL,
            user_agent TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    cur.execute("""
        CREATE INDEX IF NOT EXISTS ada_m_push_owner_idx
        ON ada_m_push_subscriptions(owner_id)
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_announcements (
            id BIGSERIAL PRIMARY KEY,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            target_url TEXT NOT NULL DEFAULT '/',
            kind TEXT NOT NULL DEFAULT 'info',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            sent_at TIMESTAMPTZ,
            sent_count INTEGER NOT NULL DEFAULT 0,
            failed_count INTEGER NOT NULL DEFAULT 0
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_announcement_reads (
            announcement_id BIGINT NOT NULL REFERENCES ada_m_announcements(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            read_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY(announcement_id, owner_id)
        )
    """)
    # Mural do chat independente de Web Push.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_chat_broadcasts (
            id BIGSERIAL PRIMARY KEY,
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'info',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_chat_broadcast_reads (
            broadcast_id BIGINT NOT NULL REFERENCES ada_m_chat_broadcasts(id) ON DELETE CASCADE,
            owner_id TEXT NOT NULL,
            read_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            PRIMARY KEY(broadcast_id, owner_id)
        )
    """)


def _owner(request: Request) -> str:
    owner = request.session.get("companion_id")
    if not isinstance(owner, str) or len(owner) < 12:
        owner = secrets.token_urlsafe(32)
        request.session["companion_id"] = owner
    return owner


def _admin(request: Request) -> None:
    if not request.session.get("ada_notifications_admin"):
        raise HTTPException(status_code=401, detail="Acesso administrativo necessário.")


def _push_configured() -> bool:
    return bool(_VAPID_PRIVATE and _VAPID_PUBLIC)


def _safe_target(value: str) -> bool:
    return value.startswith("/") and not value.startswith("//") and chr(92) not in value


def _validate_endpoint(endpoint: str) -> None:
    parsed = urlparse(endpoint)
    host = (parsed.hostname or "").lower()
    allowed = any(host == item or host.endswith("." + item) for item in _ALLOWED_PUSH_HOSTS)
    if parsed.scheme != "https" or not allowed or parsed.username or parsed.password:
        raise HTTPException(status_code=400, detail="Endpoint de notificação não permitido.")


def _send_one(subscription: dict[str, str], payload: str) -> str:
    try:
        from pywebpush import WebPushException, webpush
        webpush(
            subscription_info={
                "endpoint": subscription["endpoint"],
                "keys": {"p256dh": subscription["p256dh"], "auth": subscription["auth"]},
            },
            data=payload,
            vapid_private_key=_VAPID_PRIVATE,
            vapid_claims={"sub": _VAPID_EMAIL},
            ttl=86400,
        )
        return "sent"
    except Exception as exc:
        status = getattr(getattr(exc, "response", None), "status_code", None)
        return "expired" if status in (404, 410) else "failed"


@router.get("/api/notifications/config")
async def notifications_config() -> dict[str, Any]:
    return {"enabled": _push_configured(), "public_key": _VAPID_PUBLIC if _push_configured() else None}


@router.post("/api/notifications/subscribe")
async def notifications_subscribe(data: PushSubscription, request: Request) -> dict[str, Any]:
    if not _push_configured():
        raise HTTPException(status_code=503, detail="Notificações ainda não estão configuradas.")
    _validate_endpoint(data.endpoint)
    p256dh, auth = data.keys.get("p256dh", ""), data.keys.get("auth", "")
    if not (20 <= len(p256dh) <= 256 and 8 <= len(auth) <= 128):
        raise HTTPException(status_code=400, detail="Chaves da inscrição inválidas.")
    owner = _owner(request)
    conn = _database()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("""
                    INSERT INTO ada_m_push_subscriptions(owner_id,endpoint,p256dh,auth,user_agent)
                    VALUES(%s,%s,%s,%s,%s)
                    ON CONFLICT(endpoint) DO UPDATE SET owner_id=EXCLUDED.owner_id,
                    p256dh=EXCLUDED.p256dh,auth=EXCLUDED.auth,user_agent=EXCLUDED.user_agent,
                    updated_at=NOW()
                """, (owner, data.endpoint, p256dh, auth, request.headers.get("user-agent", "")[:500]))
    finally:
        conn.close()
    return {"subscribed": True}


@router.delete("/api/notifications/subscribe")
async def notifications_unsubscribe(request: Request) -> dict[str, Any]:
    owner = _owner(request)
    conn = _database()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("DELETE FROM ada_m_push_subscriptions WHERE owner_id=%s", (owner,))
    finally:
        conn.close()
    return {"subscribed": False}


@router.get("/api/notifications/status")
async def notifications_status(request: Request) -> dict[str, Any]:
    owner = _owner(request)
    conn = _database()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("SELECT COUNT(*) FROM ada_m_push_subscriptions WHERE owner_id=%s", (owner,))
                subscribed = cur.fetchone()[0] > 0
    finally:
        conn.close()
    return {"enabled": _push_configured(), "subscribed": subscribed}


@router.get("/api/notifications/announcements")
async def announcements_list(request: Request) -> dict[str, Any]:
    owner = _owner(request)
    conn = _database()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("""
                    SELECT a.id,a.title,a.body,a.target_url,a.kind,a.created_at,
                           (r.owner_id IS NOT NULL) AS is_read
                    FROM ada_m_announcements a
                    LEFT JOIN ada_m_announcement_reads r
                      ON r.announcement_id=a.id AND r.owner_id=%s
                    WHERE a.sent_at IS NOT NULL
                    ORDER BY a.sent_at DESC LIMIT 50
                """, (owner,))
                rows = cur.fetchall()
        items = [{
            "id": row[0], "title": row[1], "body": row[2], "url": row[3],
            "kind": row[4], "created_at": row[5].astimezone(timezone.utc).isoformat(),
            "read": row[6],
        } for row in rows]
    finally:
        conn.close()
    return {"announcements": items}


@router.post("/api/notifications/announcements/{announcement_id}/read")
async def announcement_mark_read(announcement_id: int, request: Request) -> dict[str, bool]:
    owner = _owner(request)
    conn = _database()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("""
                    INSERT INTO ada_m_announcement_reads(announcement_id,owner_id)
                    SELECT id,%s FROM ada_m_announcements
                    WHERE id=%s AND sent_at IS NOT NULL
                    ON CONFLICT DO NOTHING
                """, (owner, announcement_id))
    finally:
        conn.close()
    return {"read": True}



@router.get("/api/chat/broadcasts")
async def chat_broadcasts_list(request: Request) -> dict[str, Any]:
    owner = _owner(request)
    conn = _database()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("""
                    SELECT b.id,b.title,b.body,b.kind,b.created_at
                    FROM ada_m_chat_broadcasts b
                    LEFT JOIN ada_m_chat_broadcast_reads r
                      ON r.broadcast_id=b.id AND r.owner_id=%s
                    WHERE r.owner_id IS NULL
                    ORDER BY CASE WHEN b.kind='important' THEN 0 ELSE 1 END, b.id DESC LIMIT 20
                """, (owner,))
                rows = cur.fetchall()
        return {"messages": [{
            "id": row[0], "title": row[1], "body": row[2], "kind": row[3],
            "created_at": row[4].astimezone(timezone.utc).isoformat(),
        } for row in rows]}
    finally:
        conn.close()


@router.post("/api/chat/broadcasts/{broadcast_id}/read")
async def chat_broadcast_mark_read(broadcast_id: int, request: Request) -> dict[str, bool]:
    owner = _owner(request)
    conn = _database()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("""
                    INSERT INTO ada_m_chat_broadcast_reads(broadcast_id,owner_id)
                    SELECT id,%s FROM ada_m_chat_broadcasts WHERE id=%s
                    ON CONFLICT DO NOTHING
                """, (owner, broadcast_id))
    finally:
        conn.close()
    return {"read": True}


@router.post("/api/admin/chat/{broadcast_id}/republish")
async def admin_chat_republish(broadcast_id: int, request: Request) -> dict[str, Any]:
    """Cria uma nova publicação a partir de uma mensagem existente."""
    _admin(request)
    conn = _database()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("""
                    INSERT INTO ada_m_chat_broadcasts(title,body,kind)
                    SELECT title,body,kind FROM ada_m_chat_broadcasts WHERE id=%s
                    RETURNING id,created_at
                """, (broadcast_id,))
                row = cur.fetchone()
                if row is None:
                    raise HTTPException(status_code=404, detail="Mensagem não encontrada.")
        return {
            "id": row[0],
            "created_at": row[1].astimezone(timezone.utc).isoformat(),
            "published": True,
            "delivery": "A mensagem foi publicada novamente para todos os usuários.",
        }
    finally:
        conn.close()


@router.delete("/api/admin/chat/{broadcast_id}")
async def admin_chat_delete(broadcast_id: int, request: Request) -> dict[str, bool]:
    """Remove permanentemente uma publicação e seus recibos de leitura."""
    _admin(request)
    conn = _database()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("DELETE FROM ada_m_chat_broadcasts WHERE id=%s RETURNING id", (broadcast_id,))
                if cur.fetchone() is None:
                    raise HTTPException(status_code=404, detail="Mensagem não encontrada.")
        return {"deleted": True}
    finally:
        conn.close()


@router.get("/api/admin/chat")
async def admin_chat_page() -> FileResponse:
    return FileResponse(os.path.join(STATIC_DIR, "admin-chat.html"), headers={"Cache-Control": "no-store"})


@router.get("/api/admin/chat/history")
async def admin_chat_history(request: Request) -> dict[str, Any]:
    _admin(request)
    conn = _database()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("""
                    SELECT id,title,body,kind,created_at
                    FROM ada_m_chat_broadcasts ORDER BY id DESC LIMIT 100
                """)
                rows = cur.fetchall()
        return {"messages": [{
            "id": row[0], "title": row[1], "body": row[2], "kind": row[3],
            "created_at": row[4].astimezone(timezone.utc).isoformat(),
        } for row in rows]}
    finally:
        conn.close()


@router.post("/api/admin/chat/send")
async def admin_chat_send(data: ChatBroadcastCreate, request: Request) -> dict[str, Any]:
    _admin(request)
    conn = _database()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("""
                    INSERT INTO ada_m_chat_broadcasts(title,body,kind)
                    VALUES(%s,%s,%s) RETURNING id,created_at
                """, (data.title.strip(), data.body.strip(), data.kind))
                row = cur.fetchone()
        return {"id": row[0], "created_at": row[1].astimezone(timezone.utc).isoformat(),
                "published": True, "delivery": "Os chats consultarão este comunicado automaticamente."}
    finally:
        conn.close()


@router.get("/api/admin/notifications")
async def admin_notifications_page() -> FileResponse:
    return FileResponse(os.path.join(STATIC_DIR, "admin-notifications.html"), headers={"Cache-Control": "no-store"})


@router.post("/api/admin/notifications/login")
async def admin_notifications_login(request: Request) -> dict[str, bool]:
    if not _ADMIN_PASSWORD:
        raise HTTPException(status_code=503, detail="Configure a senha administrativa antes de ativar a Central de Avisos.")
    ip = request.client.host if request.client else "unknown"
    now = time.time()
    attempts = [t for t in _LOGIN_ATTEMPTS.get(ip, []) if now - t < 300]
    if len(attempts) >= 5:
        raise HTTPException(status_code=429, detail="Muitas tentativas. Aguarde cinco minutos.")
    try:
        data = await request.json()
    except Exception:
        raise HTTPException(status_code=400, detail="Solicitação inválida.")
    password = str(data.get("password", ""))[:512]
    if not hmac.compare_digest(password.encode(), _ADMIN_PASSWORD.encode()):
        attempts.append(now)
        _LOGIN_ATTEMPTS[ip] = attempts
        raise HTTPException(status_code=401, detail="Senha administrativa incorreta.")
    _LOGIN_ATTEMPTS.pop(ip, None)
    request.session["ada_notifications_admin"] = True
    return {"authenticated": True}


@router.post("/api/admin/notifications/logout")
async def admin_notifications_logout(request: Request) -> dict[str, bool]:
    request.session.pop("ada_notifications_admin", None)
    return {"authenticated": False}


@router.get("/api/admin/notifications/status")
async def admin_notifications_status(request: Request) -> dict[str, Any]:
    _admin(request)
    conn = _database()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("SELECT COUNT(*) FROM ada_m_push_subscriptions")
                subscriptions = cur.fetchone()[0]
                cur.execute("SELECT COUNT(*) FROM ada_m_announcements")
                announcements = cur.fetchone()[0]
        return {"subscriptions": subscriptions, "announcements": announcements, "push_configured": _push_configured()}
    finally:
        conn.close()


@router.get("/api/admin/notifications/history")
async def admin_notifications_history(request: Request) -> dict[str, Any]:
    _admin(request)
    conn = _database()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("""
                    SELECT id,title,body,target_url,kind,created_at,sent_at,sent_count,failed_count
                    FROM ada_m_announcements ORDER BY created_at DESC LIMIT 100
                """)
                rows = cur.fetchall()
        return {"announcements": [{
            "id": r[0], "title": r[1], "body": r[2], "url": r[3], "kind": r[4],
            "created_at": r[5].astimezone(timezone.utc).isoformat(),
            "sent_at": r[6].astimezone(timezone.utc).isoformat() if r[6] else None,
            "sent": r[7], "failed": r[8],
        } for r in rows]}
    finally:
        conn.close()


@router.post("/api/admin/notifications/send")
async def admin_notifications_send(data: AnnouncementCreate, request: Request) -> dict[str, Any]:
    _admin(request)
    if not _push_configured():
        raise HTTPException(status_code=503, detail="Configure as chaves VAPID antes de enviar.")
    if not _safe_target(data.url):
        raise HTTPException(status_code=400, detail="O destino deve ser uma página da ADA-M.")
    conn = _database()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("""
                    INSERT INTO ada_m_announcements(title,body,target_url,kind)
                    VALUES(%s,%s,%s,%s) RETURNING id
                """, (data.title.strip(), data.body.strip(), data.url, data.kind))
                announcement_id = cur.fetchone()[0]
                cur.execute("SELECT endpoint,p256dh,auth FROM ada_m_push_subscriptions")
                subscriptions = [{"endpoint": r[0], "p256dh": r[1], "auth": r[2]} for r in cur.fetchall()]
        payload = json.dumps({
            "id": announcement_id, "title": data.title.strip(), "body": data.body.strip(),
            "url": data.url, "kind": data.kind,
        }, ensure_ascii=False)
        semaphore = asyncio.Semaphore(12)
        async def send_limited(sub):
            async with semaphore:
                return await asyncio.to_thread(_send_one, sub, payload)
        results = await asyncio.gather(*(send_limited(sub) for sub in subscriptions)) if subscriptions else []
        sent = results.count("sent")
        failed = results.count("failed")
        expired_endpoints = [subscriptions[i]["endpoint"] for i, result in enumerate(results) if result == "expired"]
        with conn:
            with conn.cursor() as cur:
                cur.execute("""
                    UPDATE ada_m_announcements SET sent_at=NOW(),sent_count=%s,failed_count=%s
                    WHERE id=%s
                """, (sent, failed + len(expired_endpoints), announcement_id))
                if expired_endpoints:
                    cur.execute("DELETE FROM ada_m_push_subscriptions WHERE endpoint = ANY(%s)", (expired_endpoints,))
        return {"id": announcement_id, "sent": sent, "failed": failed + len(expired_endpoints), "devices": len(subscriptions)}
    finally:
        conn.close()
