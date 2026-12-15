"""Checkout Pro Mercado Pago com confirmação por webhook e aprovação administrativa."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.access_control import _admin, _db, _ensure

router = APIRouter(tags=["ADA-M Pagamentos"])
MONTHLY_PRICE_CENTS = 2000
MP_API = "https://api.mercadopago.com"


class PaymentDecision(BaseModel):
    note: str = Field(default="", max_length=500)


def _ensure_pix(cur) -> None:
    _ensure(cur)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_pix_payments (
            id CHAR(32) PRIMARY KEY,
            account_id CHAR(32) NOT NULL REFERENCES ada_m_accounts(id) ON DELETE CASCADE,
            amount_cents INTEGER NOT NULL CHECK(amount_cents=2000),
            status TEXT NOT NULL DEFAULT 'pending',
            proof_path TEXT,
            proof_mime TEXT,
            admin_note TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            decided_at TIMESTAMPTZ,
            decided_by TEXT,
            mp_payment_id TEXT,
            external_reference TEXT,
            pix_copy_paste TEXT,
            pix_qr_base64 TEXT,
            mp_status TEXT,
            mp_preference_id TEXT,
            checkout_url TEXT
        )
    """)
    cur.execute("ALTER TABLE ada_m_pix_payments ALTER COLUMN proof_path DROP NOT NULL")
    cur.execute("ALTER TABLE ada_m_pix_payments ALTER COLUMN proof_mime DROP NOT NULL")
    cur.execute("ALTER TABLE ada_m_pix_payments DROP CONSTRAINT IF EXISTS ada_m_pix_payments_status_check")
    cur.execute("ALTER TABLE ada_m_pix_payments ADD CONSTRAINT ada_m_pix_payments_status_check CHECK(status IN ('pending','paid','approved','rejected'))")
    for column, sql_type in (
        ("mp_payment_id", "TEXT"), ("external_reference", "TEXT"),
        ("pix_copy_paste", "TEXT"), ("pix_qr_base64", "TEXT"), ("mp_status", "TEXT"),
        ("mp_preference_id", "TEXT"), ("checkout_url", "TEXT")
    ):
        cur.execute(f"ALTER TABLE ada_m_pix_payments ADD COLUMN IF NOT EXISTS {column} {sql_type}")
    cur.execute("CREATE UNIQUE INDEX IF NOT EXISTS ada_m_pix_payments_mp_id_idx ON ada_m_pix_payments(mp_payment_id) WHERE mp_payment_id IS NOT NULL")
    cur.execute("CREATE INDEX IF NOT EXISTS ada_m_pix_payments_status_idx ON ada_m_pix_payments(status,created_at DESC)")


def _access_token() -> str:
    token = os.getenv("MERCADOPAGO_ACCESS_TOKEN", "").strip()
    if not token:
        raise HTTPException(status_code=503, detail="Checkout Mercado Pago indisponível: Access Token não configurado.")
    return token


def _webhook_secret() -> str:
    secret = os.getenv("MERCADOPAGO_WEBHOOK_SECRET", "").strip()
    if not secret:
        raise HTTPException(status_code=503, detail="Webhook Mercado Pago ainda não configurado.")
    return secret


def _verify_signature(signature: str | None, request_id: str | None, data_id: str | None, secret: str) -> bool:
    if not signature or not data_id:
        return False
    parts = {}
    for item in signature.split(","):
        if "=" in item:
            key, value = item.strip().split("=", 1)
            parts[key] = value
    ts, received = parts.get("ts"), parts.get("v1")
    if not ts or not received:
        return False
    manifest = f"id:{data_id.lower()};"
    if request_id:
        manifest += f"request-id:{request_id};"
    manifest += f"ts:{ts};"
    expected = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, received)


def _mp_get_payment(payment_id: str, token: str) -> dict[str, Any]:
    try:
        response = httpx.get(
            f"{MP_API}/v1/payments/{payment_id}",
            headers={"Authorization": f"Bearer {token}"},
            timeout=15.0,
        )
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="Não foi possível consultar o pagamento no Mercado Pago.") from exc


def _create_preference(token: str, payload: dict[str, Any], idempotency_key: str) -> dict[str, Any]:
    try:
        response = httpx.post(
            f"{MP_API}/checkout/preferences",
            json=payload,
            headers={"Authorization": f"Bearer {token}", "X-Idempotency-Key": idempotency_key},
            timeout=20.0,
        )
        response.raise_for_status()
        return response.json()
    except (httpx.HTTPError, ValueError) as exc:
        raise HTTPException(status_code=502, detail="O Mercado Pago não conseguiu criar o checkout. Verifique as credenciais e tente novamente.") from exc


@router.get("/api/access/pix")
def public_pix_info() -> dict[str, Any]:
    return {
        "provider": "Mercado Pago", "price_cents": MONTHLY_PRICE_CENTS,
        "price": "R$ 20,00", "plan": "Mensal",
        "instructions": "Crie um checkout individual e pague com Pix, cartão ou outro meio disponível no Mercado Pago."
    }


@router.post("/api/access/pix")
def create_checkout_payment(request: Request) -> dict[str, Any]:
    account_id = request.session.get("ada_account_id")
    if not isinstance(account_id, str) or len(account_id) != 32:
        raise HTTPException(status_code=401, detail="Entre na sua conta antes de continuar.")
    token = _access_token()
    payment_id = secrets.token_hex(16)
    external_reference = f"ada-m-{payment_id}"
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("SELECT email,status FROM ada_m_accounts WHERE id=%s", (account_id,))
                account = cur.fetchone()
                if not account or account[1] != "active":
                    raise HTTPException(status_code=403, detail="Conta inexistente ou suspensa.")
                cur.execute("""
                    SELECT id,checkout_url FROM ada_m_pix_payments
                    WHERE account_id=%s AND status IN ('pending','paid')
                    ORDER BY created_at DESC LIMIT 1
                """, (account_id,))
                existing = cur.fetchone()
                if existing and existing[1]:
                    return {"payment_id": existing[0].strip(), "status": "pending",
                            "checkout_url": existing[1], "price": "R$ 20,00",
                            "message": "Você já possui um pagamento em aberto."}
                cur.execute("""
                    INSERT INTO ada_m_pix_payments(id,account_id,amount_cents,status,external_reference)
                    VALUES(%s,%s,2000,'pending',%s)
                """, (payment_id, account_id, external_reference))
                email = account[0]

        base_url = os.getenv("ADA_PUBLIC_BASE_URL", "https://o00o.com.br").rstrip("/")
        payload = {
            "items": [{
                "id": "ada-m-monthly",
                "title": "Assinatura mensal ADA-M — 30 dias",
                "description": "Acesso mensal à ADA-M",
                "quantity": 1,
                "currency_id": "BRL",
                "unit_price": 20.00,
            }],
            "payer": {"email": email},
            "external_reference": external_reference,
            "notification_url": base_url + "/api/webhooks/mercadopago",
            "back_urls": {
                "success": base_url + "/conta?pagamento=retorno",
                "pending": base_url + "/conta?pagamento=pendente",
                "failure": base_url + "/conta?pagamento=falhou",
            },
            "auto_return": "approved",
            "statement_descriptor": "ADA-M",
        }
        preference = _create_preference(token, payload, payment_id)
        checkout_url = preference.get("init_point")
        if not checkout_url or not preference.get("id"):
            raise HTTPException(status_code=502, detail="O Mercado Pago não retornou o endereço do checkout.")
        with conn:
            with conn.cursor() as cur:
                cur.execute("""
                    UPDATE ada_m_pix_payments
                    SET mp_preference_id=%s,checkout_url=%s,mp_status='checkout_created'
                    WHERE id=%s
                """, (str(preference["id"]), checkout_url, payment_id))
        return {
            "payment_id": payment_id, "status": "pending",
            "checkout_url": checkout_url, "price": "R$ 20,00",
            "message": "Checkout criado. Conclua o pagamento no Mercado Pago. A confirmação será automática."
        }
    finally:
        conn.close()


@router.get("/api/access/payments/me")
def my_pix_payments(request: Request) -> dict[str, Any]:
    account_id = request.session.get("ada_account_id")
    if not isinstance(account_id, str) or len(account_id) != 32:
        raise HTTPException(status_code=401, detail="Entre na sua conta.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("""
                    SELECT id,status,amount_cents,created_at,decided_at,admin_note,mp_status
                    FROM ada_m_pix_payments WHERE account_id=%s
                    ORDER BY created_at DESC LIMIT 20
                """, (account_id,))
                rows = cur.fetchall()
        return {"payments": [{
            "id": r[0].strip(), "status": r[1], "amount_cents": r[2],
            "price": "R$ 20,00", "created_at": r[3].isoformat(),
            "decided_at": r[4].isoformat() if r[4] else None,
            "note": r[5], "provider_status": r[6]
        } for r in rows]}
    finally:
        conn.close()


@router.post("/api/webhooks/mercadopago")
async def mercadopago_webhook(request: Request) -> dict[str, bool]:
    secret = _webhook_secret()
    body = await request.json()
    data_id = request.query_params.get("data.id") or str((body.get("data") or {}).get("id") or "")
    if not _verify_signature(request.headers.get("x-signature"),
                              request.headers.get("x-request-id"), data_id, secret):
        raise HTTPException(status_code=401, detail="Assinatura do webhook inválida.")
    event_type = body.get("type") or request.query_params.get("type")
    if event_type != "payment":
        return {"received": True}
    mp = _mp_get_payment(data_id, _access_token())
    external_reference = str(mp.get("external_reference") or "")
    if mp.get("status") != "approved" or mp.get("currency_id") != "BRL":
        return {"received": True}
    try:
        amount_cents = round(float(mp.get("transaction_amount", 0)) * 100)
    except (TypeError, ValueError):
        return {"received": True}
    if amount_cents != MONTHLY_PRICE_CENTS:
        return {"received": True}
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("""
                    UPDATE ada_m_pix_payments
                    SET status='paid',mp_payment_id=%s,mp_status='approved'
                    WHERE external_reference=%s AND amount_cents=2000
                      AND status='pending'
                      AND (mp_payment_id IS NULL OR mp_payment_id=%s)
                """, (str(mp.get("id")), external_reference, str(mp.get("id"))))
        return {"received": True}
    finally:
        conn.close()


@router.get("/api/admin/pix/payments")
def admin_pix_payments(request: Request, status: str = "pending") -> dict[str, Any]:
    _admin(request)
    if status not in {"pending", "paid", "approved", "rejected", "all"}:
        raise HTTPException(status_code=422, detail="Filtro inválido.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("""
                    SELECT p.id,p.account_id,a.email,p.amount_cents,p.status,p.created_at,p.decided_at,p.admin_note,p.mp_payment_id
                    FROM ada_m_pix_payments p JOIN ada_m_accounts a ON a.id=p.account_id
                    WHERE (%s='all' OR p.status=%s)
                    ORDER BY p.created_at DESC LIMIT 200
                """, (status, status))
                rows = cur.fetchall()
        return {"payments": [{
            "id": r[0].strip(), "account_id": r[1].strip(), "email": r[2],
            "amount_cents": r[3], "price": "R$ 20,00", "status": r[4],
            "created_at": r[5].isoformat(), "decided_at": r[6].isoformat() if r[6] else None,
            "note": r[7], "provider_payment_id": r[8]
        } for r in rows]}
    finally:
        conn.close()


@router.post("/api/admin/pix/payments/{payment_id}/approve")
def approve_pix_payment(payment_id: str, data: PaymentDecision, request: Request) -> dict[str, Any]:
    _admin(request)
    if not re.fullmatch(r"[a-f0-9]{32}", payment_id or ""):
        raise HTTPException(status_code=404, detail="Pagamento não encontrado.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("SELECT account_id,status,mp_payment_id FROM ada_m_pix_payments WHERE id=%s FOR UPDATE", (payment_id,))
                row = cur.fetchone()
                if not row:
                    raise HTTPException(status_code=404, detail="Pagamento não encontrado.")
                if row[1] != "paid" or not row[2]:
                    raise HTTPException(status_code=409, detail="Só é possível aprovar após a confirmação automática do Mercado Pago.")
                account_id = row[0].strip()
                cur.execute("UPDATE ada_m_pix_payments SET status='approved',admin_note=%s,decided_at=NOW(),decided_by='admin' WHERE id=%s", (data.note.strip(), payment_id))
                cur.execute("""
                    WITH anchor AS (
                        SELECT GREATEST(COALESCE(MAX(expires_at),NOW()),NOW()) AS starts_at
                        FROM ada_m_subscriptions WHERE account_id=%s AND status='active'
                    )
                    INSERT INTO ada_m_subscriptions(account_id,status,starts_at,expires_at,payment_reference,admin_note)
                    SELECT %s,'active',anchor.starts_at,anchor.starts_at + INTERVAL '1 month',%s,%s FROM anchor
                """, (account_id, account_id, "checkout:" + payment_id, "Checkout Mercado Pago aprovado manualmente. " + data.note.strip()))
        return {"approved": True, "payment_id": payment_id, "subscription": "active"}
    finally:
        conn.close()


@router.post("/api/admin/pix/payments/{payment_id}/reject")
def reject_pix_payment(payment_id: str, data: PaymentDecision, request: Request) -> dict[str, Any]:
    _admin(request)
    if not re.fullmatch(r"[a-f0-9]{32}", payment_id or ""):
        raise HTTPException(status_code=404, detail="Pagamento não encontrado.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("UPDATE ada_m_pix_payments SET status='rejected',admin_note=%s,decided_at=NOW(),decided_by='admin' WHERE id=%s AND status='pending' RETURNING id", (data.note.strip(), payment_id))
                if not cur.fetchone():
                    raise HTTPException(status_code=409, detail="Só é possível rejeitar um pagamento ainda não confirmado.")
        return {"rejected": True, "payment_id": payment_id}
    finally:
        conn.close()
