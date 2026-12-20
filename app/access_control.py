"""Contas, assinaturas e controles de acesso da ADA-M.

A identidade anônima (companion_id) é preservada e vinculada à conta; nenhum
owner_id legado é reescrito. A aplicação do bloqueio é ativada explicitamente
após a implantação da interface de cadastro/login.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from datetime import datetime, timezone
from typing import Any

import psycopg
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

router = APIRouter(tags=["ADA-M Access"])
_EMAIL = re.compile(r"^[^\s@]{1,64}@[^\s@]{1,190}\.[^\s@]{2,24}$")
_ATTEMPTS: dict[str, list[float]] = {}


class Credentials(BaseModel):
    email: str = Field(min_length=5, max_length=254)
    password: str = Field(min_length=10, max_length=256)


class AccessSettingsUpdate(BaseModel):
    global_chat_enabled: bool
    access_control_enforced: bool


class GrantSubscription(BaseModel):
    account_id: str = Field(min_length=32, max_length=32, pattern="^[a-f0-9]{32}$")
    days: int = Field(ge=1, le=3660)
    note: str = Field(default="", max_length=500)


def _db():
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        raise HTTPException(status_code=503, detail="Banco de dados persistente não configurado.")
    try:
        return psycopg.connect(url, connect_timeout=5)
    except Exception as exc:
        print(f"ADA-M access database unavailable ({type(exc).__name__})")
        raise HTTPException(status_code=503, detail="Banco de dados de acesso indisponível.") from exc


def _ensure(cur) -> None:
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_accounts (
            id CHAR(32) PRIMARY KEY,
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'active' CHECK (status IN ('active','suspended')),
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_account_sessions (
            companion_id TEXT PRIMARY KEY,
            account_id CHAR(32) NOT NULL REFERENCES ada_m_accounts(id) ON DELETE CASCADE,
            linked_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS ada_m_account_sessions_account_idx ON ada_m_account_sessions(account_id)")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_subscriptions (
            id BIGSERIAL PRIMARY KEY,
            account_id CHAR(32) NOT NULL REFERENCES ada_m_accounts(id) ON DELETE CASCADE,
            status TEXT NOT NULL CHECK (status IN ('pending','active','expired','suspended')),
            starts_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            expires_at TIMESTAMPTZ NOT NULL,
            payment_reference TEXT NOT NULL DEFAULT '',
            admin_note TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS ada_m_subscriptions_account_idx ON ada_m_subscriptions(account_id, expires_at DESC)")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_access_settings (
            id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
            global_chat_enabled BOOLEAN NOT NULL DEFAULT TRUE,
            access_control_enforced BOOLEAN NOT NULL DEFAULT FALSE,
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    cur.execute("INSERT INTO ada_m_access_settings(id) VALUES(1) ON CONFLICT(id) DO NOTHING")


def _hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=64)
    return "scrypt$" + salt.hex() + "$" + digest.hex()


def _verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, salt_hex, digest_hex = encoded.split("$", 2)
        if algorithm != "scrypt":
            return False
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex), n=2**14, r=8, p=1, dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def _companion_id(request: Request) -> str:
    owner = request.session.get("companion_id")
    if not isinstance(owner, str) or len(owner) < 12:
        owner = secrets.token_urlsafe(32)
        request.session["companion_id"] = owner
    return owner


def _is_admin(request: Request) -> bool:
    return bool(request.session.get("ada_notifications_admin"))


def _settings(cur) -> dict[str, Any]:
    cur.execute("SELECT global_chat_enabled,access_control_enforced,updated_at FROM ada_m_access_settings WHERE id=1")
    row = cur.fetchone()
    return {"global_chat_enabled": row[0], "access_control_enforced": row[1], "updated_at": row[2].astimezone(timezone.utc).isoformat()}


def _account_access(cur, account_id: str | None) -> dict[str, Any]:
    if not account_id:
        return {"authenticated": False, "account_id": None, "email": None, "account_status": None, "subscription_status": "none", "expires_at": None, "paid_access": False}
    cur.execute("SELECT email,status FROM ada_m_accounts WHERE id=%s", (account_id,))
    account = cur.fetchone()
    if not account:
        return {"authenticated": False, "account_id": None, "email": None, "account_status": None, "subscription_status": "none", "expires_at": None, "paid_access": False}
    cur.execute("""
        SELECT status,expires_at FROM ada_m_subscriptions
        WHERE account_id=%s AND status='active' AND expires_at>NOW()
        ORDER BY expires_at DESC LIMIT 1
    """, (account_id,))
    sub = cur.fetchone()
    return {
        "authenticated": True, "account_id": account_id, "email": account[0],
        "account_status": account[1],
        "subscription_status": "active" if sub and account[1] == "active" else "none",
        "expires_at": sub[1].astimezone(timezone.utc).isoformat() if sub else None,
        "paid_access": bool(sub and account[1] == "active"),
    }


def _admin(request: Request) -> None:
    if not _is_admin(request):
        raise HTTPException(status_code=401, detail="Acesso administrativo necessário.")


def _rate_limit(request: Request, action: str) -> None:
    ip = request.client.host if request.client else "unknown"
    key = action + ":" + ip
    now = time.time()
    attempts = [stamp for stamp in _ATTEMPTS.get(key, []) if now - stamp < 900]
    if len(attempts) >= 8:
        raise HTTPException(status_code=429, detail="Muitas tentativas. Aguarde 15 minutos.")
    attempts.append(now)
    _ATTEMPTS[key] = attempts


@router.post("/api/access/register")
def register(data: Credentials, request: Request) -> dict[str, Any]:
    email = data.email.strip().lower()
    if not _EMAIL.fullmatch(email):
        raise HTTPException(status_code=422, detail="Informe um e-mail válido.")
    _rate_limit(request, "register")
    owner = _companion_id(request)
    conn = _db()
    account_id = secrets.token_hex(16)
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("""
                    INSERT INTO ada_m_accounts(id,email,password_hash)
                    VALUES(%s,%s,%s) ON CONFLICT(email) DO NOTHING RETURNING id
                """, (account_id, email, _hash_password(data.password)))
                row = cur.fetchone()
                if not row:
                    raise HTTPException(status_code=409, detail="Este e-mail já possui uma conta. Entre na sua conta.")
                cur.execute("""
                    INSERT INTO ada_m_account_sessions(companion_id,account_id)
                    VALUES(%s,%s) ON CONFLICT(companion_id) DO UPDATE SET account_id=EXCLUDED.account_id
                """, (owner, account_id))
        request.session["ada_account_id"] = account_id
        return {"created": True, "access": {"authenticated": True, "account_id": account_id, "email": email, "account_status": "active", "subscription_status": "none", "expires_at": None, "paid_access": False}}
    finally:
        conn.close()


@router.post("/api/access/login")
def login(data: Credentials, request: Request) -> dict[str, Any]:
    email = data.email.strip().lower()
    _rate_limit(request, "login")
    owner = _companion_id(request)
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("SELECT id,password_hash,status FROM ada_m_accounts WHERE email=%s", (email,))
                row = cur.fetchone()
                if not row or not _verify_password(data.password, row[1]):
                    raise HTTPException(status_code=401, detail="E-mail ou senha incorretos.")
                if row[2] != "active":
                    raise HTTPException(status_code=403, detail="Esta conta está suspensa. Entre em contato com o administrador.")
                ip = request.client.host if request.client else "unknown"
                _ATTEMPTS.pop("login:" + ip, None)
                cur.execute("""
                    INSERT INTO ada_m_account_sessions(companion_id,account_id)
                    VALUES(%s,%s) ON CONFLICT(companion_id) DO UPDATE SET account_id=EXCLUDED.account_id
                """, (owner, row[0]))
                access = _account_access(cur, row[0])
        request.session["ada_account_id"] = row[0]
        return {"authenticated": True, "access": access}
    finally:
        conn.close()


@router.post("/api/access/logout")
def logout(request: Request) -> dict[str, bool]:
    request.session.pop("ada_account_id", None)
    return {"authenticated": False}


@router.get("/api/access/me")
def access_me(request: Request, response: Response) -> dict[str, Any]:
    # O estado de autorização muda imediatamente após suspensão/aprovação.
    # Nunca permitir que navegador, proxy ou CDN reutilize uma resposta antiga.
    response.headers["Cache-Control"] = "no-store, private"
    response.headers["Pragma"] = "no-cache"
    response.headers["Vary"] = "Cookie"
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                settings = _settings(cur)
                access = _account_access(cur, request.session.get("ada_account_id"))
        return {"access": access, "global_chat_enabled": settings["global_chat_enabled"], "access_control_enforced": settings["access_control_enforced"], "admin": _is_admin(request)}
    finally:
        conn.close()


def require_chat_access(request: Request) -> None:
    # A sessão administrativa autoriza somente rotas /api/admin/*.
    # Ela nunca deve ignorar suspensão, login ou assinatura no endpoint do chat.
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                settings = _settings(cur)
                if not settings["global_chat_enabled"]:
                    raise HTTPException(status_code=503, detail="O chat está temporariamente bloqueado pela administração.")
                if not settings["access_control_enforced"]:
                    return
                account_id = request.session.get("ada_account_id")
                access = _account_access(cur, account_id)
                if not access["authenticated"]:
                    raise HTTPException(status_code=401, detail="Entre na sua conta para continuar.")
                if access["account_status"] != "active" or not access["paid_access"]:
                    raise HTTPException(status_code=402, detail="Assinatura não ativa. Regularize o pagamento para continuar.")
    finally:
        conn.close()


@router.get("/api/admin/access/settings")
def admin_access_settings(request: Request) -> dict[str, Any]:
    _admin(request)
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                return _settings(cur)
    finally:
        conn.close()


@router.put("/api/admin/access/settings")
def admin_update_access_settings(data: AccessSettingsUpdate, request: Request) -> dict[str, Any]:
    _admin(request)
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("""
                    UPDATE ada_m_access_settings
                    SET global_chat_enabled=%s,access_control_enforced=%s,updated_at=NOW()
                    WHERE id=1
                """, (data.global_chat_enabled, data.access_control_enforced))
                return _settings(cur)
    finally:
        conn.close()


@router.get("/api/admin/access/accounts")
def admin_access_accounts(request: Request, q: str = "") -> dict[str, Any]:
    _admin(request)
    term = q.strip().lower()[:254]
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("""
                    SELECT a.id,a.email,a.status,a.created_at,
                           s.status,s.expires_at
                    FROM ada_m_accounts a
                    LEFT JOIN LATERAL (
                        SELECT status,expires_at FROM ada_m_subscriptions
                        WHERE account_id=a.id ORDER BY expires_at DESC LIMIT 1
                    ) s ON TRUE
                    WHERE (%s='' OR a.email ILIKE %s)
                    ORDER BY a.created_at DESC LIMIT 100
                """, (term, "%" + term + "%"))
                rows = cur.fetchall()
        return {"accounts": [{
            "id": r[0].strip(), "email": r[1], "account_status": r[2],
            "created_at": r[3].astimezone(timezone.utc).isoformat(),
            "subscription_status": r[4] or "none",
            "expires_at": r[5].astimezone(timezone.utc).isoformat() if r[5] else None,
        } for r in rows]}
    finally:
        conn.close()


@router.patch("/api/admin/access/accounts/{account_id}")
def admin_update_account_status(account_id: str, request: Request, status: str) -> dict[str, Any]:
    _admin(request)
    if status not in {"active", "suspended"}:
        raise HTTPException(status_code=422, detail="Status deve ser active ou suspended.")
    if not re.fullmatch(r"[a-f0-9]{32}", account_id or ""):
        raise HTTPException(status_code=404, detail="Conta não encontrada.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("UPDATE ada_m_accounts SET status=%s,updated_at=NOW() WHERE id=%s RETURNING id,email,status", (status, account_id))
                row = cur.fetchone()
                if not row:
                    raise HTTPException(status_code=404, detail="Conta não encontrada.")
        return {"updated": True, "account_id": row[0].strip(), "email": row[1], "account_status": row[2]}
    finally:
        conn.close()


@router.post("/api/admin/access/accounts/{account_id}/reset-subscription")
def admin_reset_subscription(account_id: str, request: Request) -> dict[str, Any]:
    """Zera imediatamente o prazo de todas as assinaturas ativas da conta."""
    _admin(request)
    if not re.fullmatch(r"[a-f0-9]{32}", account_id or ""):
        raise HTTPException(status_code=404, detail="Conta não encontrada.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("SELECT id FROM ada_m_accounts WHERE id=%s FOR UPDATE", (account_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="Conta não encontrada.")
                cur.execute("""
                    UPDATE ada_m_subscriptions
                    SET status='expired', expires_at=NOW(),
                        admin_note=CASE WHEN admin_note='' THEN 'Assinatura encerrada manualmente pelo ADM.'
                                        ELSE admin_note || ' | Encerrada manualmente pelo ADM.' END
                    WHERE account_id=%s AND status='active' AND expires_at>NOW()
                    RETURNING id
                """, (account_id,))
                affected = len(cur.fetchall())
        return {"reset": True, "account_id": account_id, "subscriptions_reset": affected}
    finally:
        conn.close()


@router.delete("/api/admin/access/accounts/{account_id}")
def admin_delete_account(account_id: str, request: Request) -> dict[str, Any]:
    """Remove uma conta e seus dados vinculados; comprovantes privados são apagados após o commit."""
    _admin(request)
    if not re.fullmatch(r"[a-f0-9]{32}", account_id or ""):
        raise HTTPException(status_code=404, detail="Conta não encontrada.")

    # Importação local evita dependência circular: pix_payments usa este módulo.
    from app.pix_payments import _ensure_pix, _private_dir

    conn = _db()
    proof_paths: list[str] = []
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("SELECT email FROM ada_m_accounts WHERE id=%s FOR UPDATE", (account_id,))
                account = cur.fetchone()
                if not account:
                    raise HTTPException(status_code=404, detail="Conta não encontrada.")
                cur.execute("SELECT proof_path FROM ada_m_pix_payments WHERE account_id=%s", (account_id,))
                proof_paths = [row[0] for row in cur.fetchall() if row[0]]
                cur.execute("DELETE FROM ada_m_accounts WHERE id=%s", (account_id,))
        # FK ON DELETE CASCADE remove sessões, assinaturas e registros de pagamento.
        # Só apagamos arquivos que estejam diretamente na pasta privada configurada.
        private_dir = _private_dir().resolve()
        for raw_path in proof_paths:
            try:
                path = __import__("pathlib").Path(raw_path).resolve()
                if path.parent == private_dir:
                    path.unlink(missing_ok=True)
            except OSError:
                pass
        return {"deleted": True, "account_id": account_id, "email": account[0]}
    finally:
        conn.close()


@router.post("/api/admin/access/grant")
def admin_grant_subscription(data: GrantSubscription, request: Request) -> dict[str, Any]:
    _admin(request)
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute("SELECT id FROM ada_m_accounts WHERE id=%s", (data.account_id,))
                if not cur.fetchone():
                    raise HTTPException(status_code=404, detail="Conta não encontrada.")
                cur.execute("""
                    INSERT INTO ada_m_subscriptions(account_id,status,starts_at,expires_at,admin_note)
                    VALUES(%s,'active',NOW(),NOW() + (%s * INTERVAL '1 day'),%s)
                    RETURNING id,expires_at
                """, (data.account_id, data.days, data.note.strip()))
                row = cur.fetchone()
        return {"granted": True, "subscription_id": row[0], "expires_at": row[1].astimezone(timezone.utc).isoformat()}
    finally:
        conn.close()


@router.delete("/api/access/account")
def self_delete_account(request: Request) -> dict[str, Any]:
    """Permite que o próprio titular autenticado solicite a exclusão da conta."""
    account_id = request.session.get("ada_account_id")
    if not account_id or not re.fullmatch(r"[a-f0-9]{32}", str(account_id)):
        raise HTTPException(status_code=401, detail="Entre na sua conta para solicitar a exclusão.")
    from app.pix_payments import _ensure_pix, _private_dir

    conn = _db()
    proof_paths: list[str] = []
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("SELECT email FROM ada_m_accounts WHERE id=%s FOR UPDATE", (account_id,))
                account = cur.fetchone()
                if not account:
                    raise HTTPException(status_code=404, detail="Conta não encontrada.")
                cur.execute("SELECT proof_path FROM ada_m_pix_payments WHERE account_id=%s", (account_id,))
                proof_paths = [row[0] for row in cur.fetchall() if row[0]]
                cur.execute("DELETE FROM ada_m_accounts WHERE id=%s", (account_id,))
        request.session.pop("ada_account_id", None)
        request.session.pop("companion_id", None)
        private_dir = _private_dir().resolve()
        for raw_path in proof_paths:
            try:
                path = __import__("pathlib").Path(raw_path).resolve()
                if path.parent == private_dir:
                    path.unlink(missing_ok=True)
            except OSError:
                pass
        return {"deleted": True, "email": account[0]}
    finally:
        conn.close()
