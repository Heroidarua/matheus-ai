"""Checkout Stripe com ativação automática de assinaturas ADA-M."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import time
from typing import Any

import httpx
from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field

from app.access_control import _admin, _db, _ensure

router = APIRouter(tags=["ADA-M Stripe"])
MONTHLY_PRICE_CENTS = 2000
STRIPE_API = "https://api.stripe.com/v1"
ACCOUNT_ID_RE = re.compile(r"^[a-f0-9]{32}$")


class PaymentDecision(BaseModel):
    note: str = Field(default="", max_length=500)


def _secret() -> str:
    value = os.getenv("STRIPE_SECRET_KEY", "").strip()
    if not value.startswith("sk_live_"):
        raise HTTPException(status_code=503, detail="Stripe de produção não configurado no servidor.")
    return value


def _ensure_stripe(cur) -> None:
    _ensure(cur)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_stripe_payments (
            id CHAR(32) PRIMARY KEY,
            account_id CHAR(32) NOT NULL REFERENCES ada_m_accounts(id) ON DELETE CASCADE,
            stripe_session_id TEXT NOT NULL UNIQUE,
            stripe_payment_intent TEXT,
            amount_cents INTEGER NOT NULL,
            currency TEXT NOT NULL DEFAULT 'brl',
            status TEXT NOT NULL DEFAULT 'pending',
            customer_email TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            paid_at TIMESTAMPTZ,
            decided_at TIMESTAMPTZ,
            decided_by TEXT,
            admin_note TEXT NOT NULL DEFAULT ''
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS ada_m_stripe_payments_status_idx ON ada_m_stripe_payments(status,created_at DESC)")
    # Garante que uma mesma sessão paga nunca crie duas assinaturas, inclusive em webhooks concorrentes.
    cur.execute("""
        CREATE UNIQUE INDEX IF NOT EXISTS ada_m_stripe_subscription_payment_unique
        ON ada_m_subscriptions(payment_reference)
        WHERE payment_reference LIKE 'stripe:%'
    """)
    # Só ativa a exigência de assinatura quando as duas credenciais de produção
    # estão presentes; assim, uma implantação incompleta não bloqueia os usuários.
    stripe_key = os.getenv("STRIPE_SECRET_KEY", "").strip()
    webhook_key = os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()
    if stripe_key.startswith("sk_live_") and webhook_key.startswith("whsec_"):
        cur.execute("UPDATE ada_m_access_settings SET access_control_enforced=TRUE,updated_at=NOW() WHERE id=1")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_stripe_events (
            event_id TEXT PRIMARY KEY,
            event_type TEXT NOT NULL,
            processed_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)


def _account_id(request: Request) -> str:
    account_id = request.session.get("ada_account_id")
    if not isinstance(account_id, str) or not ACCOUNT_ID_RE.fullmatch(account_id):
        raise HTTPException(status_code=401, detail="Entre na sua conta antes de continuar.")
    return account_id


def _site_url(request: Request) -> str:
    configured = os.getenv("ADA_PUBLIC_URL", "").strip().rstrip("/")
    if configured.startswith("https://"):
        return configured
    return str(request.base_url).rstrip("/")


async def _stripe_post(path: str, data: dict[str, str], idempotency_key: str | None = None) -> dict[str, Any]:
    headers = {"Authorization": f"Bearer {_secret()}"}
    if idempotency_key:
        headers["Idempotency-Key"] = idempotency_key
    try:
        async with httpx.AsyncClient(timeout=httpx.Timeout(20, connect=6)) as client:
            response = await client.post(f"{STRIPE_API}{path}", data=data, headers=headers)
        payload = response.json()
        if response.status_code >= 400:
            message = (payload.get("error") or {}).get("message", "Falha ao criar pagamento no Stripe.")
            print(f"ADA-M Stripe API HTTP {response.status_code}: {str(message)[:240]}")
            raise HTTPException(status_code=502, detail="O Stripe não conseguiu iniciar o pagamento. Verifique as formas de pagamento habilitadas na conta Stripe.")
        return payload
    except httpx.HTTPError as exc:
        print(f"ADA-M Stripe connection error: {type(exc).__name__}")
        raise HTTPException(status_code=502, detail="Não foi possível conectar ao Stripe.") from exc


@router.post("/api/access/stripe/checkout")
async def create_checkout(request: Request) -> dict[str, Any]:
    account_id = _account_id(request)
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_stripe(cur)
                cur.execute("SELECT email,status FROM ada_m_accounts WHERE id=%s", (account_id,))
                account = cur.fetchone()
                if not account or account[1] != "active":
                    raise HTTPException(status_code=403, detail="Conta inexistente ou suspensa.")
    finally:
        conn.close()

    base = _site_url(request)
    session = await _stripe_post("/checkout/sessions", {
        "mode": "payment",
        "success_url": base + "/conta?stripe=success&session_id={CHECKOUT_SESSION_ID}",
        "cancel_url": base + "/conta?stripe=cancel",
        "locale": "pt-BR",
        "customer_email": account[0],
        "client_reference_id": account_id,
        "metadata[account_id]": account_id,
        "metadata[plan]": "ADA-M Mensal 30 dias",
        "line_items[0][quantity]": "1",
        "line_items[0][price_data][currency]": "brl",
        "line_items[0][price_data][unit_amount]": str(MONTHLY_PRICE_CENTS),
        "line_items[0][price_data][product_data][name]": "Assinatura ADA-M — 30 dias",
        "line_items[0][price_data][product_data][description]": "Acesso à ADA-M por 30 dias após confirmação do pagamento.",
        "payment_intent_data[metadata][account_id]": account_id,
    }, idempotency_key="ada-m-checkout-" + account_id + "-" + secrets.token_hex(8))

    session_id = str(session.get("id") or "")
    checkout_url = str(session.get("url") or "")
    if not session_id.startswith("cs_live_") or not checkout_url.startswith("https://checkout.stripe.com/"):
        raise HTTPException(status_code=502, detail="O Stripe retornou uma sessão de checkout inválida.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_stripe(cur)
                payment_id = secrets.token_hex(16)
                cur.execute("""
                    INSERT INTO ada_m_stripe_payments
                    (id,account_id,stripe_session_id,amount_cents,currency,status,customer_email)
                    VALUES(%s,%s,%s,%s,'brl','pending',%s)
                    ON CONFLICT(stripe_session_id) DO NOTHING
                """, (payment_id, account_id, session_id, MONTHLY_PRICE_CENTS, account[0]))
    finally:
        conn.close()
    return {"checkout_url": checkout_url, "session_id": session_id, "price": "R$ 20,00", "plan": "30 dias"}


def _verify_signature(payload: bytes, signature_header: str, secret: str) -> bool:
    timestamp = None
    signatures = []
    for part in (signature_header or "").split(","):
        key, sep, value = part.partition("=")
        if not sep:
            continue
        if key == "t":
            timestamp = value
        elif key == "v1":
            signatures.append(value)
    if not timestamp or not signatures:
        return False
    try:
        ts = int(timestamp)
    except ValueError:
        return False
    if abs(time.time() - ts) > 300:
        return False
    signed = timestamp.encode() + b"." + payload
    expected = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return any(hmac.compare_digest(expected, item) for item in signatures)


@router.post("/api/stripe/webhook")
async def stripe_webhook(request: Request) -> dict[str, bool]:
    secret = os.getenv("STRIPE_WEBHOOK_SECRET", "").strip()
    if not secret.startswith("whsec_"):
        raise HTTPException(status_code=503, detail="Webhook Stripe não configurado.")
    raw = await request.body()
    if not _verify_signature(raw, request.headers.get("stripe-signature", ""), secret):
        raise HTTPException(status_code=400, detail="Assinatura do webhook inválida.")
    try:
        event = await request.json()
    except ValueError:
        raise HTTPException(status_code=400, detail="Evento Stripe inválido.")
    event_id = str(event.get("id") or "")
    event_type = str(event.get("type") or "")
    obj = ((event.get("data") or {}).get("object") or {})
    if not event_id:
        raise HTTPException(status_code=400, detail="Evento sem identificador.")
    supported = {
        "checkout.session.completed",
        "checkout.session.async_payment_succeeded",
        "checkout.session.async_payment_failed",
        "checkout.session.expired",
    }
    if event_type not in supported:
        return {"received": True}

    # Não processa sessões de teste, outros produtos/modos ou referências divergentes.
    session_id = str(obj.get("id") or "")
    metadata = obj.get("metadata") or {}
    metadata_account = str(metadata.get("account_id") or "")
    metadata_plan = str(metadata.get("plan") or "")
    reference_account = str(obj.get("client_reference_id") or "")
    if not session_id.startswith("cs_live_"):
        raise HTTPException(status_code=400, detail="Sessão Stripe de produção inválida.")
    if obj.get("livemode") is not True or obj.get("mode") != "payment":
        raise HTTPException(status_code=400, detail="Sessão Stripe não corresponde a pagamento de produção.")
    if not ACCOUNT_ID_RE.fullmatch(metadata_account) or metadata_account != reference_account:
        raise HTTPException(status_code=400, detail="Referência da conta inválida no evento Stripe.")
    if metadata_plan != "ADA-M Mensal 30 dias":
        raise HTTPException(status_code=400, detail="Plano Stripe não corresponde à assinatura ADA-M.")
    amount = int(obj.get("amount_total") or 0)
    currency = str(obj.get("currency") or "").lower()
    if amount != MONTHLY_PRICE_CENTS or currency != "brl":
        raise HTTPException(status_code=400, detail="Valor ou moeda do pagamento não corresponde ao plano ADA-M.")
    payment_status = str(obj.get("payment_status") or "")
    if event_type in {"checkout.session.completed", "checkout.session.async_payment_succeeded"} and payment_status != "paid":
        # Pix pode concluir de forma assíncrona; completed com unpaid não libera nada.
        return {"received": True}

    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_stripe(cur)
                cur.execute(
                    "SELECT id FROM ada_m_stripe_events WHERE event_id=%s",
                    (event_id,),
                )
                if cur.fetchone():
                    return {"received": True}

                cur.execute(
                    "SELECT id,account_id,status FROM ada_m_stripe_payments WHERE stripe_session_id=%s FOR UPDATE",
                    (session_id,),
                )
                payment = cur.fetchone()
                if payment:
                    payment_id, account_id, current_status = payment
                    if account_id.strip() != metadata_account:
                        raise HTTPException(status_code=400, detail="A sessão Stripe não pertence à conta informada.")
                else:
                    cur.execute("SELECT email,status FROM ada_m_accounts WHERE id=%s", (metadata_account,))
                    account = cur.fetchone()
                    if not account:
                        # Falha transacional: Stripe poderá reenviar após a conta/sessão ser reconciliada.
                        raise HTTPException(status_code=500, detail="Conta da sessão Stripe ainda não encontrada.")
                    payment_id = secrets.token_hex(16)
                    account_id = metadata_account
                    current_status = "pending"
                    cur.execute("""
                        INSERT INTO ada_m_stripe_payments
                        (id,account_id,stripe_session_id,stripe_payment_intent,amount_cents,currency,status,customer_email,paid_at)
                        VALUES(%s,%s,%s,%s,%s,%s,'pending',%s,CASE WHEN %s THEN NOW() ELSE NULL END)
                    """, (
                        payment_id, account_id, session_id, obj.get("payment_intent"),
                        amount, currency, account[0], payment_status == "paid",
                    ))

                if event_type in {"checkout.session.completed", "checkout.session.async_payment_succeeded"}:
                    # Serializa ativações de pagamentos diferentes da mesma conta; o índice único
                    # abaixo também protege contra reentregas concorrentes da mesma sessão.
                    cur.execute("SELECT id FROM ada_m_accounts WHERE id=%s FOR UPDATE", (account_id,))
                    if not cur.fetchone():
                        raise HTTPException(status_code=500, detail="Conta do pagamento não encontrada.")
                    # Uma assinatura por checkout. Eventos diferentes/repetidos da mesma sessão
                    # não podem conceder períodos adicionais.
                    if current_status not in {"activated", "approved"}:
                        cur.execute("""
                            WITH anchor AS (
                                SELECT GREATEST(COALESCE(MAX(expires_at),NOW()),NOW()) AS starts_at
                                FROM ada_m_subscriptions
                                WHERE account_id=%s AND status='active'
                            )
                            INSERT INTO ada_m_subscriptions
                                (account_id,status,starts_at,expires_at,payment_reference,admin_note)
                            SELECT %s,'active',anchor.starts_at,
                                   anchor.starts_at + INTERVAL '30 days',
                                   %s,'Pagamento Stripe confirmado automaticamente.'
                            FROM anchor
                            WHERE NOT EXISTS (
                                SELECT 1 FROM ada_m_subscriptions WHERE payment_reference=%s
                            )
                        """, (account_id, account_id, "stripe:" + payment_id, "stripe:" + payment_id))
                        cur.execute("""
                            UPDATE ada_m_stripe_payments
                            SET status='activated',
                                stripe_payment_intent=COALESCE(%s,stripe_payment_intent),
                                paid_at=COALESCE(paid_at,NOW()),
                                admin_note='Pagamento confirmado; assinatura ativada automaticamente por 30 dias.'
                            WHERE id=%s
                        """, (obj.get("payment_intent"), payment_id))
                elif event_type == "checkout.session.async_payment_failed":
                    cur.execute("""
                        UPDATE ada_m_stripe_payments SET status='failed'
                        WHERE id=%s AND status='pending'
                    """, (payment_id,))
                elif event_type == "checkout.session.expired":
                    cur.execute("""
                        UPDATE ada_m_stripe_payments SET status='expired'
                        WHERE id=%s AND status='pending'
                    """, (payment_id,))

                # Registra o evento somente depois do processamento bem-sucedido,
                # na mesma transação das alterações da assinatura.
                cur.execute(
                    "INSERT INTO ada_m_stripe_events(event_id,event_type) VALUES(%s,%s) ON CONFLICT(event_id) DO NOTHING",
                    (event_id, event_type),
                )
    finally:
        conn.close()
    return {"received": True}


@router.get("/api/access/stripe/payments/me")
def my_stripe_payments(request: Request) -> dict[str, Any]:
    account_id = _account_id(request)
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_stripe(cur)
                cur.execute("""
                    SELECT status,amount_cents,created_at,paid_at,admin_note
                    FROM ada_m_stripe_payments WHERE account_id=%s
                    ORDER BY created_at DESC LIMIT 20
                """, (account_id,))
                rows = cur.fetchall()
        return {"payments": [{
            "status": row[0], "amount_cents": row[1], "price": "R$ 20,00",
            "created_at": row[2].isoformat(), "paid_at": row[3].isoformat() if row[3] else None,
            "note": row[4]
        } for row in rows]}
    finally:
        conn.close()


@router.get("/api/admin/stripe/payments")
def admin_stripe_payments(request: Request, status: str = "activated") -> dict[str, Any]:
    _admin(request)
    allowed = {"pending", "paid_pending_approval", "activated", "approved", "rejected", "failed", "expired", "all"}
    if status not in allowed:
        raise HTTPException(status_code=422, detail="Filtro inválido.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_stripe(cur)
                cur.execute("""
                    SELECT p.id,p.account_id,p.customer_email,p.amount_cents,p.status,p.created_at,p.paid_at,p.decided_at,p.admin_note
                    FROM ada_m_stripe_payments p
                    WHERE (%s='all' OR p.status=%s)
                    ORDER BY p.created_at DESC LIMIT 200
                """, (status, status))
                rows = cur.fetchall()
        return {"payments": [{
            "id": row[0].strip(), "account_id": row[1].strip(), "email": row[2],
            "amount_cents": row[3], "price": "R$ 20,00", "status": row[4],
            "created_at": row[5].isoformat(), "paid_at": row[6].isoformat() if row[6] else None,
            "decided_at": row[7].isoformat() if row[7] else None, "note": row[8]
        } for row in rows]}
    finally:
        conn.close()


@router.post("/api/admin/stripe/payments/{payment_id}/approve")
def approve_stripe_payment(payment_id: str, data: PaymentDecision, request: Request) -> dict[str, Any]:
    _admin(request)
    if not re.fullmatch(r"[a-f0-9]{32}", payment_id or ""):
        raise HTTPException(status_code=404, detail="Pagamento não encontrado.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_stripe(cur)
                cur.execute("SELECT account_id,status,amount_cents,currency FROM ada_m_stripe_payments WHERE id=%s FOR UPDATE", (payment_id,))
                row = cur.fetchone()
                if not row:
                    raise HTTPException(status_code=404, detail="Pagamento não encontrado.")
                if row[1] != "paid_pending_approval" or row[2] != MONTHLY_PRICE_CENTS or row[3] != "brl":
                    raise HTTPException(status_code=409, detail="Pagamento ainda não foi confirmado pelo Stripe.")
                account_id = row[0].strip()
                cur.execute("""
                    UPDATE ada_m_stripe_payments SET status='approved',admin_note=%s,decided_at=NOW(),decided_by='admin'
                    WHERE id=%s AND status='paid_pending_approval'
                """, (data.note.strip(), payment_id))
                cur.execute("""
                    WITH anchor AS (
                        SELECT GREATEST(COALESCE(MAX(expires_at),NOW()),NOW()) AS starts_at
                        FROM ada_m_subscriptions WHERE account_id=%s AND status='active'
                    )
                    INSERT INTO ada_m_subscriptions(account_id,status,starts_at,expires_at,payment_reference,admin_note)
                    SELECT %s,'active',anchor.starts_at,anchor.starts_at + INTERVAL '30 days',%s,%s FROM anchor
                """, (account_id, account_id, "stripe:" + payment_id, "Stripe R$ 20,00 confirmado. " + data.note.strip()))
        return {"approved": True, "payment_id": payment_id, "subscription": "active"}
    finally:
        conn.close()


@router.post("/api/admin/stripe/payments/{payment_id}/reject")
def reject_stripe_payment(payment_id: str, data: PaymentDecision, request: Request) -> dict[str, Any]:
    _admin(request)
    if not re.fullmatch(r"[a-f0-9]{32}", payment_id or ""):
        raise HTTPException(status_code=404, detail="Pagamento não encontrado.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_stripe(cur)
                cur.execute("""
                    UPDATE ada_m_stripe_payments SET status='rejected',admin_note=%s,decided_at=NOW(),decided_by='admin'
                    WHERE id=%s AND status='paid_pending_approval' RETURNING id
                """, (data.note.strip(), payment_id))
                if not cur.fetchone():
                    raise HTTPException(status_code=409, detail="Só é possível rejeitar pagamentos confirmados e ainda não decididos.")
        return {"rejected": True, "payment_id": payment_id}
    finally:
        conn.close()
