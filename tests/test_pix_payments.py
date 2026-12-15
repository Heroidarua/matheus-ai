import hashlib
import hmac

from app.pix_payments import MONTHLY_PRICE_CENTS, _verify_signature


def test_monthly_price_is_twenty_reais():
    assert MONTHLY_PRICE_CENTS == 2000


def test_webhook_signature_validation():
    secret = "webhook-test-secret"
    data_id = "123456"
    request_id = "request-abc"
    ts = "1700000000"
    manifest = f"id:{data_id};request-id:{request_id};ts:{ts};"
    digest = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    signature = f"ts={ts},v1={digest}"
    assert _verify_signature(signature, request_id, data_id, secret)
    assert not _verify_signature(signature, request_id, "654321", secret)
    assert not _verify_signature(signature, request_id, data_id, "wrong-secret")


def test_webhook_signature_accepts_optional_request_id():
    secret = "secret"
    data_id = "987"
    ts = "1700000001"
    manifest = f"id:{data_id};ts:{ts};"
    digest = hmac.new(secret.encode(), manifest.encode(), hashlib.sha256).hexdigest()
    assert _verify_signature(f"ts={ts},v1={digest}", None, data_id, secret)
