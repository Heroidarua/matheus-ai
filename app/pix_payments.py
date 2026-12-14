"""Fluxo de pagamento Pix manual da ADA-M (comprovante + aprovação administrativa)."""
from __future__ import annotations

import os
import secrets
from pathlib import Path
from typing import Any

from fastapi import APIRouter, File, HTTPException, Request, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.access_control import _admin, _db, _ensure

router = APIRouter(tags=["ADA-M Pix"])
DEFAULT_PIX_KEY = "562cc2de-7775-4303-9ec5-866f19d9b2c0"
MONTHLY_PRICE_CENTS = 2000
PIX_HOLDER = "MATHEUS CARLOS MARINHO"
PIX_CITY = "MANAUS"


def _pix_field(field_id: str, value: str) -> str:
    length = len(value.encode("utf-8"))
    if length > 99:
        raise ValueError("Campo Pix excede o limite do padrão EMV.")
    return f"{field_id}{length:02d}{value}"


def _pix_crc16(payload: str) -> str:
    crc = 0xFFFF
    for byte in payload.encode("utf-8"):
        crc ^= byte << 8
        for _ in range(8):
            crc = ((crc << 1) ^ 0x1021) & 0xFFFF if crc & 0x8000 else (crc << 1) & 0xFFFF
    return f"{crc:04X}"


def build_pix_copy_paste(pix_key: str) -> str:
    """Gera BR Code Pix estático com valor fixo e CRC16/CCITT-FALSE."""
    key = pix_key.strip()
    if key != DEFAULT_PIX_KEY:
        raise ValueError("A chave Pix configurada não corresponde à chave validada da ADA-M.")
    merchant = _pix_field("00", "br.gov.bcb.pix") + _pix_field("01", key)
    additional = _pix_field("05", "***")
    payload = (
        _pix_field("00", "01")
        + _pix_field("01", "11")
        + _pix_field("26", merchant)
        + _pix_field("52", "0000")
        + _pix_field("53", "986")
        + _pix_field("54", "20.00")
        + _pix_field("58", "BR")
        + _pix_field("59", PIX_HOLDER)
        + _pix_field("60", PIX_CITY)
        + _pix_field("62", additional)
        + "6304"
    )
    return payload + _pix_crc16(payload)
MAX_PROOF_BYTES = 5 * 1024 * 1024
ALLOWED_PROOFS = {
    "application/pdf": (".pdf", b"%PDF-"),
    "image/jpeg": (".jpg", b"\xff\xd8\xff"),
    "image/png": (".png", b"\x89PNG\r\n\x1a\n"),
    "image/webp": (".webp", b"RIFF"),
}


class PixSettingsUpdate(BaseModel):
    pix_key: str = Field(min_length=8, max_length=160)
    instructions: str = Field(default="Após pagar, envie o comprovante. O acesso será liberado após a conferência.", max_length=1000)


class PaymentDecision(BaseModel):
    note: str = Field(default="", max_length=500)


def _ensure_pix(cur) -> None:
    _ensure(cur)
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_pix_settings (
            id SMALLINT PRIMARY KEY DEFAULT 1 CHECK(id=1),
            pix_key TEXT NOT NULL,
            pix_holder TEXT NOT NULL DEFAULT '',
            instructions TEXT NOT NULL DEFAULT '',
            price_cents INTEGER NOT NULL DEFAULT 2000 CHECK(price_cents=2000),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    cur.execute("""
        INSERT INTO ada_m_pix_settings(id,pix_key,pix_holder,instructions)
        VALUES(1,%s,%s,%s) ON CONFLICT(id) DO NOTHING
    """, (DEFAULT_PIX_KEY, PIX_HOLDER, "Pague R$ 20,00 pelo Pix e envie o comprovante. A liberação é manual após a conferência."))
    # Migração única: corrige também instalações que já tinham uma configuração
    # antiga gravada no banco, sem sobrescrever futuras alterações feitas pelo ADM.
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_pix_migrations (
            version TEXT PRIMARY KEY,
            applied_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    cur.execute("SELECT 1 FROM ada_m_pix_migrations WHERE version='pix-key-2026-12-14'")
    if not cur.fetchone():
        cur.execute("""
            UPDATE ada_m_pix_settings
            SET pix_key=%s,pix_holder=%s,price_cents=2000,updated_at=NOW()
            WHERE id=1
        """, (DEFAULT_PIX_KEY, PIX_HOLDER))
        cur.execute("INSERT INTO ada_m_pix_migrations(version) VALUES('pix-key-2026-12-14')")
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_pix_payments (
            id CHAR(32) PRIMARY KEY,
            account_id CHAR(32) NOT NULL REFERENCES ada_m_accounts(id) ON DELETE CASCADE,
            amount_cents INTEGER NOT NULL CHECK(amount_cents=2000),
            status TEXT NOT NULL CHECK(status IN ('pending','approved','rejected')),
            proof_path TEXT NOT NULL,
            proof_mime TEXT NOT NULL,
            admin_note TEXT NOT NULL DEFAULT '',
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            decided_at TIMESTAMPTZ,
            decided_by TEXT
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS ada_m_pix_payments_status_idx ON ada_m_pix_payments(status,created_at DESC)")


def _settings(cur) -> dict[str, Any]:
    cur.execute("SELECT pix_key,instructions,price_cents,updated_at FROM ada_m_pix_settings WHERE id=1")
    row = cur.fetchone()
    return {"pix_key": row[0], "instructions": row[1],
            "price_cents": row[2], "price": "R$ 20,00",
            "updated_at": row[3].isoformat()}


def _private_dir() -> Path:
    path = Path(os.getenv("ADA_PRIVATE_UPLOAD_DIR", "/opt/ada-m-private/payments")).resolve()
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        path.chmod(0o700)
    except OSError:
        pass
    return path


@router.get("/api/access/pix")
def public_pix_info() -> dict[str, Any]:
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cfg = _settings(cur)
        try:
            copy_paste = build_pix_copy_paste(cfg["pix_key"])
        except ValueError as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        return {"pix_key": cfg["pix_key"], "pix_copy_paste": copy_paste,
                "pix_holder": PIX_HOLDER, "instructions": cfg["instructions"],
                "price_cents": cfg["price_cents"],
                "price": cfg["price"], "plan": "Mensal"}
    finally:
        conn.close()


@router.post("/api/access/payments")
async def submit_pix_payment(request: Request, proof: UploadFile = File(...)) -> dict[str, Any]:
    account_id = request.session.get("ada_account_id")
    if not isinstance(account_id, str) or len(account_id) != 32:
        raise HTTPException(status_code=401, detail="Entre na sua conta antes de enviar o comprovante.")
    mime = (proof.content_type or "").lower()
    if mime not in ALLOWED_PROOFS:
        raise HTTPException(status_code=415, detail="Envie um comprovante em PDF, JPG, PNG ou WEBP.")
    data = await proof.read(MAX_PROOF_BYTES + 1)
    if len(data) > MAX_PROOF_BYTES:
        raise HTTPException(status_code=413, detail="O comprovante deve ter no máximo 5 MB.")
    suffix, signature = ALLOWED_PROOFS[mime]
    if not data.startswith(signature) or (mime == "image/webp" and data[8:12] != b"WEBP"):
        raise HTTPException(status_code=415, detail="O arquivo não corresponde ao formato informado.")
    payment_id = secrets.token_hex(16)
    directory = _private_dir()
    destination = directory / (payment_id + suffix)
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("SELECT status FROM ada_m_accounts WHERE id=%s", (account_id,))
                account = cur.fetchone()
                if not account or account[0] != "active":
                    raise HTTPException(status_code=403, detail="Conta inexistente ou suspensa.")
                cur.execute("SELECT id FROM ada_m_pix_payments WHERE account_id=%s AND status='pending' LIMIT 1", (account_id,))
                if cur.fetchone():
                    raise HTTPException(status_code=409, detail="Você já possui um pagamento aguardando análise.")
                destination.write_bytes(data)
                try:
                    destination.chmod(0o600)
                except OSError:
                    pass
                cur.execute("""
                    INSERT INTO ada_m_pix_payments(id,account_id,amount_cents,status,proof_path,proof_mime)
                    VALUES(%s,%s,2000,'pending',%s,%s)
                """, (payment_id, account_id, str(destination), mime))
    except Exception:
        destination.unlink(missing_ok=True)
        raise
    finally:
        conn.close()
    return {"submitted": True, "payment_id": payment_id, "status": "pending",
            "message": "Comprovante enviado. Aguarde a conferência administrativa."}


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
                    SELECT id,status,amount_cents,created_at,decided_at,admin_note
                    FROM ada_m_pix_payments WHERE account_id=%s
                    ORDER BY created_at DESC LIMIT 20
                """, (account_id,))
                rows = cur.fetchall()
        return {"payments": [{"id": r[0].strip(), "status": r[1], "amount_cents": r[2],
            "price": "R$ 20,00", "created_at": r[3].isoformat(),
            "decided_at": r[4].isoformat() if r[4] else None, "note": r[5]} for r in rows]}
    finally:
        conn.close()


@router.get("/api/admin/pix/settings")
def admin_pix_settings(request: Request) -> dict[str, Any]:
    _admin(request)
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                return _settings(cur)
    finally:
        conn.close()


@router.put("/api/admin/pix/settings")
def admin_update_pix_settings(data: PixSettingsUpdate, request: Request) -> dict[str, Any]:
    _admin(request)
    key = data.pix_key.strip()
    if not key or len(key) > 160:
        raise HTTPException(status_code=422, detail="Chave Pix inválida.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("""
                    UPDATE ada_m_pix_settings SET pix_key=%s,pix_holder='',instructions=%s,updated_at=NOW()
                    WHERE id=1
                """, (key, data.instructions.strip()))
                return _settings(cur)
    finally:
        conn.close()


@router.get("/api/admin/pix/payments")
def admin_pix_payments(request: Request, status: str = "pending") -> dict[str, Any]:
    _admin(request)
    if status not in {"pending", "approved", "rejected", "all"}:
        raise HTTPException(status_code=422, detail="Filtro inválido.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("""
                    SELECT p.id,p.account_id,a.email,p.amount_cents,p.status,p.created_at,p.decided_at,p.admin_note
                    FROM ada_m_pix_payments p JOIN ada_m_accounts a ON a.id=p.account_id
                    WHERE (%s='all' OR p.status=%s)
                    ORDER BY p.created_at DESC LIMIT 200
                """, (status, status))
                rows = cur.fetchall()
        return {"payments": [{"id": r[0].strip(), "account_id": r[1].strip(), "email": r[2],
            "amount_cents": r[3], "price": "R$ 20,00", "status": r[4],
            "created_at": r[5].isoformat(), "decided_at": r[6].isoformat() if r[6] else None,
            "note": r[7]} for r in rows]}
    finally:
        conn.close()


@router.get("/api/admin/pix/payments/{payment_id}/proof")
def admin_pix_proof(payment_id: str, request: Request):
    _admin(request)
    import re
    if not re.fullmatch(r"[a-f0-9]{32}", payment_id or ""):
        raise HTTPException(status_code=404, detail="Comprovante não encontrado.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("SELECT proof_path,proof_mime FROM ada_m_pix_payments WHERE id=%s", (payment_id,))
                row = cur.fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Comprovante não encontrado.")
        path = Path(row[0]).resolve()
        if path.parent != _private_dir() or not path.is_file():
            raise HTTPException(status_code=404, detail="Arquivo não encontrado.")
        return FileResponse(path, media_type=row[1], filename="comprovante-" + payment_id,
                            headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff",
                                     "Content-Security-Policy": "default-src 'none'; sandbox"})
    finally:
        conn.close()


@router.post("/api/admin/pix/payments/{payment_id}/approve")
def approve_pix_payment(payment_id: str, data: PaymentDecision, request: Request) -> dict[str, Any]:
    _admin(request)
    if not __import__("re").fullmatch(r"[a-f0-9]{32}", payment_id or ""):
        raise HTTPException(status_code=404, detail="Pagamento não encontrado.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("SELECT account_id,status FROM ada_m_pix_payments WHERE id=%s FOR UPDATE", (payment_id,))
                row = cur.fetchone()
                if not row:
                    raise HTTPException(status_code=404, detail="Pagamento não encontrado.")
                if row[1] != "pending":
                    raise HTTPException(status_code=409, detail="Este pagamento já foi analisado.")
                account_id = row[0].strip()
                cur.execute("UPDATE ada_m_pix_payments SET status='approved',admin_note=%s,decided_at=NOW(),decided_by='admin' WHERE id=%s", (data.note.strip(), payment_id))
                cur.execute("""
                    WITH anchor AS (
                        SELECT GREATEST(COALESCE(MAX(expires_at),NOW()),NOW()) AS starts_at
                        FROM ada_m_subscriptions
                        WHERE account_id=%s AND status='active'
                    )
                    INSERT INTO ada_m_subscriptions(account_id,status,starts_at,expires_at,payment_reference,admin_note)
                    SELECT %s,'active',anchor.starts_at,anchor.starts_at + INTERVAL '1 month',%s,%s
                    FROM anchor
                """, (account_id, account_id, "pix:" + payment_id, "Pix aprovado manualmente. " + data.note.strip()))
        return {"approved": True, "payment_id": payment_id, "subscription": "active"}
    finally:
        conn.close()


@router.post("/api/admin/pix/payments/{payment_id}/reject")
def reject_pix_payment(payment_id: str, data: PaymentDecision, request: Request) -> dict[str, Any]:
    _admin(request)
    import re
    if not re.fullmatch(r"[a-f0-9]{32}", payment_id or ""):
        raise HTTPException(status_code=404, detail="Pagamento não encontrado.")
    conn = _db()
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure_pix(cur)
                cur.execute("SELECT status FROM ada_m_pix_payments WHERE id=%s FOR UPDATE", (payment_id,))
                row = cur.fetchone()
                if not row:
                    raise HTTPException(status_code=404, detail="Pagamento não encontrado.")
                if row[0] != "pending":
                    raise HTTPException(status_code=409, detail="Este pagamento já foi analisado.")
                cur.execute("UPDATE ada_m_pix_payments SET status='rejected',admin_note=%s,decided_at=NOW(),decided_by='admin' WHERE id=%s", (data.note.strip(), payment_id))
        return {"rejected": True, "payment_id": payment_id}
    finally:
        conn.close()
