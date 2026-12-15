"""Pagamento Pix manual da ADA-M com envio privado de comprovante e aprovação administrativa."""
from __future__ import annotations

import base64
import binascii
import os
import re
import secrets
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.access_control import _admin, _db, _ensure

router = APIRouter(tags=["ADA-M Pagamentos"])
MONTHLY_PRICE_CENTS = 2000
DEFAULT_PIX_KEY = "562cc2de-7775-4303-9ec5-866f19d9b2c0"
MAX_PROOF_BYTES = 5 * 1024 * 1024

PIX_MERCHANT_NAME = "MATHEUS MARINHO"
PIX_MERCHANT_CITY = "MANAUS"


def _emv_field(tag: str, value: str) -> str:
    return f"{tag}{len(value.encode('utf-8')):02d}{value}"


def _crc16_ccitt(payload: str) -> str:
    crc = 0xFFFF
    for byte in payload.encode("utf-8"):
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return f"{crc:04X}"


def build_pix_copy_paste(pix_key: str | None = None) -> str:
    key = (pix_key or os.getenv("ADA_PIX_KEY", DEFAULT_PIX_KEY)).strip()
    merchant_account = _emv_field("00", "br.gov.bcb.pix") + _emv_field("01", key)
    additional_data = _emv_field("05", "***")
    payload = (
        _emv_field("00", "01")
        + _emv_field("01", "11")
        + _emv_field("26", merchant_account)
        + _emv_field("52", "0000")
        + _emv_field("53", "986")
        + _emv_field("54", "20.00")
        + _emv_field("58", "BR")
        + _emv_field("59", PIX_MERCHANT_NAME)
        + _emv_field("60", PIX_MERCHANT_CITY)
        + _emv_field("62", additional_data)
    )
    return payload + "6304" + _crc16_ccitt(payload + "6304")


ALLOWED_PROOF_TYPES = {"image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp"}
PROOF_SIGNATURES = {"image/jpeg": lambda data: data.startswith(bytes.fromhex("ffd8ff")), "image/png": lambda data: data.startswith(bytes.fromhex("89504e470d0a1a0a")), "image/webp": lambda data: len(data) >= 12 and data.startswith(b"RIFF") and data[8:12] == b"WEBP"}


class PaymentDecision(BaseModel):
    note: str = Field(default="", max_length=500)


class ProofUpload(BaseModel):
    filename: str = Field(min_length=1, max_length=180)
    content_type: str
    data_base64: str = Field(min_length=1, max_length=7_000_000)


def _private_dir() -> Path:
    path = Path(os.getenv("ADA_PRIVATE_DIR", "/opt/ada-m/private")).resolve()
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    try:
        path.chmod(0o700)
    except OSError:
        pass
    return path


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
            decided_by TEXT
        )
    """)
    for column, sql_type in (("proof_path", "TEXT"), ("proof_mime", "TEXT"), ("admin_note", "TEXT NOT NULL DEFAULT ''")):
        cur.execute(f"ALTER TABLE ada_m_pix_payments ADD COLUMN IF NOT EXISTS {column} {sql_type}")
    cur.execute("ALTER TABLE ada_m_pix_payments ALTER COLUMN proof_path DROP NOT NULL")
    cur.execute("ALTER TABLE ada_m_pix_payments ALTER COLUMN proof_mime DROP NOT NULL")
    cur.execute("ALTER TABLE ada_m_pix_payments DROP CONSTRAINT IF EXISTS ada_m_pix_payments_status_check")
    cur.execute("ALTER TABLE ada_m_pix_payments ADD CONSTRAINT ada_m_pix_payments_status_check CHECK(status IN ('pending','paid','approved','rejected'))")
    cur.execute("CREATE INDEX IF NOT EXISTS ada_m_pix_payments_status_idx ON ada_m_pix_payments(status,created_at DESC)")


def _account_id(request: Request) -> str:
    account_id = request.session.get("ada_account_id")
    if not isinstance(account_id, str) or len(account_id) != 32:
        raise HTTPException(status_code=401, detail="Entre na sua conta antes de continuar.")
    return account_id


@router.get("/api/access/pix")
def public_pix_info() -> dict[str, Any]:
    return {
        "provider": "Pix", "price_cents": MONTHLY_PRICE_CENTS, "price": "R$ 20,00",
        "plan": "Mensal", "pix_key": os.getenv("ADA_PIX_KEY", DEFAULT_PIX_KEY).strip(),
        "pix_copy_paste": build_pix_copy_paste(),
        "instructions": "Faça um Pix de R$ 20,00 para a chave informada, depois envie o comprovante. O acesso será liberado após conferência manual."
    }


@router.post("/api/access/pix")
def create_pix_payment(request: Request) -> dict[str, Any]:
    account_id = _account_id(request)
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("SELECT status FROM ada_m_accounts WHERE id=%s", (account_id,))
                account = cur.fetchone()
                if not account or account[0] != "active":
                    raise HTTPException(status_code=403, detail="Conta inexistente ou suspensa.")
                cur.execute("""
                    SELECT id FROM ada_m_pix_payments
                    WHERE account_id=%s AND status='pending'
                    ORDER BY created_at DESC LIMIT 1
                """, (account_id,))
                existing = cur.fetchone()
                if existing:
                    return {"payment_id": existing[0].strip(), "status": "pending", "price": "R$ 20,00", "message": "Você já possui uma solicitação Pix pendente."}
                payment_id = secrets.token_hex(16)
                cur.execute("""
                    INSERT INTO ada_m_pix_payments(id,account_id,amount_cents,status)
                    VALUES(%s,%s,2000,'pending')
                """, (payment_id, account_id))
        return {
            "payment_id": payment_id, "status": "pending", "price": "R$ 20,00",
            "pix_key": os.getenv("ADA_PIX_KEY", DEFAULT_PIX_KEY).strip(),
            "pix_copy_paste": build_pix_copy_paste(),
            "message": "Solicitação criada. Faça o Pix de R$ 20,00 e envie o comprovante."
        }
    finally:
        conn.close()


@router.post("/api/access/pix/{payment_id}/proof")
def upload_pix_proof(payment_id: str, data: ProofUpload, request: Request) -> dict[str, Any]:
    account_id = _account_id(request)
    if not re.fullmatch(r"[a-f0-9]{32}", payment_id or ""):
        raise HTTPException(status_code=404, detail="Pagamento não encontrado.")
    suffix = ALLOWED_PROOF_TYPES.get(data.content_type.lower())
    if not suffix:
        raise HTTPException(status_code=415, detail="PDFs não são aceitos. Envie somente uma imagem JPG, PNG ou WEBP do comprovante.")
    try:
        raw = base64.b64decode(data.data_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(status_code=422, detail="Arquivo de comprovante inválido.")
    if not raw or len(raw) > MAX_PROOF_BYTES:
        raise HTTPException(status_code=413, detail="A imagem do comprovante deve ter até 5 MB.")
    if not PROOF_SIGNATURES[data.content_type.lower()](raw):
        raise HTTPException(status_code=415, detail="Arquivo inválido: envie uma imagem JPG, PNG ou WEBP. PDFs não são aceitos.")
    path = _private_dir() / f"{payment_id}{suffix}"
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("SELECT status FROM ada_m_pix_payments WHERE id=%s AND account_id=%s FOR UPDATE", (payment_id, account_id))
                row = cur.fetchone()
                if not row:
                    raise HTTPException(status_code=404, detail="Pagamento não encontrado.")
                if row[0] != "pending":
                    raise HTTPException(status_code=409, detail="Este pagamento não está mais pendente.")
                path.write_bytes(raw)
                try:
                    path.chmod(0o600)
                except OSError:
                    pass
                cur.execute("UPDATE ada_m_pix_payments SET proof_path=%s,proof_mime=%s WHERE id=%s", (str(path), data.content_type.lower(), payment_id))
        return {"uploaded": True, "message": "Comprovante enviado. Aguarde a conferência administrativa."}
    finally:
        conn.close()


@router.get("/api/access/payments/me")
def my_pix_payments(request: Request) -> dict[str, Any]:
    account_id = _account_id(request)
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("""
                    SELECT id,status,amount_cents,created_at,decided_at,admin_note,proof_path
                    FROM ada_m_pix_payments WHERE account_id=%s
                    ORDER BY created_at DESC LIMIT 20
                """, (account_id,))
                rows = cur.fetchall()
        return {"payments": [{
            "id": r[0].strip(), "status": r[1], "amount_cents": r[2],
            "price": "R$ 20,00", "created_at": r[3].isoformat(),
            "decided_at": r[4].isoformat() if r[4] else None,
            "note": r[5], "proof_uploaded": bool(r[6])
        } for r in rows]}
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
                    SELECT p.id,p.account_id,a.email,p.amount_cents,p.status,p.created_at,p.decided_at,p.admin_note,p.proof_path
                    FROM ada_m_pix_payments p JOIN ada_m_accounts a ON a.id=p.account_id
                    WHERE (%s='all' OR p.status=%s)
                    ORDER BY p.created_at DESC LIMIT 200
                """, (status, status))
                rows = cur.fetchall()
        return {"payments": [{
            "id": r[0].strip(), "account_id": r[1].strip(), "email": r[2],
            "amount_cents": r[3], "price": "R$ 20,00", "status": r[4],
            "created_at": r[5].isoformat(), "decided_at": r[6].isoformat() if r[6] else None,
            "note": r[7], "proof_available": bool(r[8])
        } for r in rows]}
    finally:
        conn.close()


@router.get("/api/admin/pix/payments/{payment_id}/proof")
def admin_pix_proof(payment_id: str, request: Request):
    _admin(request)
    if not re.fullmatch(r"[a-f0-9]{32}", payment_id or ""):
        raise HTTPException(status_code=404, detail="Comprovante não encontrado.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("SELECT proof_path,proof_mime FROM ada_m_pix_payments WHERE id=%s", (payment_id,))
                row = cur.fetchone()
        if not row or not row[0]:
            raise HTTPException(status_code=404, detail="Comprovante ainda não enviado.")
        path = Path(row[0]).resolve()
        if path.parent != _private_dir() or not path.is_file():
            raise HTTPException(status_code=404, detail="Arquivo de comprovante indisponível.")
        return FileResponse(path, media_type=row[1] or "application/octet-stream", filename=path.name)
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
                cur.execute("SELECT account_id,status,proof_path FROM ada_m_pix_payments WHERE id=%s FOR UPDATE", (payment_id,))
                row = cur.fetchone()
                if not row:
                    raise HTTPException(status_code=404, detail="Pagamento não encontrado.")
                if row[1] != "pending" or not row[2]:
                    raise HTTPException(status_code=409, detail="Envie e confira o comprovante antes de aprovar.")
                account_id = row[0].strip()
                cur.execute("UPDATE ada_m_pix_payments SET status='approved',admin_note=%s,decided_at=NOW(),decided_by='admin' WHERE id=%s", (data.note.strip(), payment_id))
                cur.execute("""
                    WITH anchor AS (
                        SELECT GREATEST(COALESCE(MAX(expires_at),NOW()),NOW()) AS starts_at
                        FROM ada_m_subscriptions WHERE account_id=%s AND status='active'
                    )
                    INSERT INTO ada_m_subscriptions(account_id,status,starts_at,expires_at,payment_reference,admin_note)
                    SELECT %s,'active',anchor.starts_at,anchor.starts_at + INTERVAL '30 days',%s,%s FROM anchor
                """, (account_id, account_id, "pix-manual:" + payment_id, "Pix de R$ 20,00 conferido manualmente. " + data.note.strip()))
        return {"approved": True, "payment_id": payment_id, "subscription": "active"}
    finally:
        conn.close()


@router.post("/api/admin/pix/payments/{payment_id}/reject")
def reject_pix_payment(payment_id: str, data: PaymentDecision, request: Request) -> dict[str, Any]:
    _admin(request)
    if not re.fullmatch(r"[a-f0-9]{32}", payment_id or ""):
        raise HTTPException(status_code=404, detail="Pagamento não encontrado.")
    conn = _db()
    proof = None
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("UPDATE ada_m_pix_payments SET status='rejected',admin_note=%s,decided_at=NOW(),decided_by='admin' WHERE id=%s AND status='pending' RETURNING id,proof_path", (data.note.strip(), payment_id))
                row = cur.fetchone()
                if not row:
                    raise HTTPException(status_code=409, detail="Só é possível rejeitar um pagamento pendente.")
                proof = row[1]
        if proof:
            path = Path(proof).resolve()
            if path.parent == _private_dir():
                path.unlink(missing_ok=True)
        return {"rejected": True, "payment_id": payment_id}
    finally:
        conn.close()
