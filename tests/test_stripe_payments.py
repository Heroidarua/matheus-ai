from __future__ import annotations

import hashlib
import hmac

from app import stripe_payments


def _header(payload: bytes, secret: str, timestamp: int) -> str:
    signed = str(timestamp).encode() + b"." + payload
    digest = hmac.new(secret.encode(), signed, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={digest}"


def test_stripe_signature_accepts_valid_payload(monkeypatch):
    payload = b'{"id":"evt_test","type":"checkout.session.completed"}'
    monkeypatch.setattr(stripe_payments.time, "time", lambda: 1_800_000_000)
    header = _header(payload, "whsec_unit_test", 1_800_000_000)
    assert stripe_payments._verify_signature(payload, header, "whsec_unit_test")


def test_stripe_signature_rejects_modified_payload(monkeypatch):
    payload = b'{"id":"evt_test"}'
    monkeypatch.setattr(stripe_payments.time, "time", lambda: 1_800_000_000)
    header = _header(payload, "whsec_unit_test", 1_800_000_000)
    assert not stripe_payments._verify_signature(payload + b" ", header, "whsec_unit_test")


def test_stripe_signature_rejects_stale_timestamp(monkeypatch):
    payload = b'{"id":"evt_test"}'
    monkeypatch.setattr(stripe_payments.time, "time", lambda: 1_800_000_000)
    header = _header(payload, "whsec_unit_test", 1_799_999_000)
    assert not stripe_payments._verify_signature(payload, header, "whsec_unit_test")
