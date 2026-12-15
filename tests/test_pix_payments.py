from app.pix_payments import ALLOWED_PROOF_TYPES, DEFAULT_PIX_KEY, MONTHLY_PRICE_CENTS


def test_monthly_price_is_twenty_reais():
    assert MONTHLY_PRICE_CENTS == 2000


def test_pix_key_is_configured():
    assert DEFAULT_PIX_KEY == "562cc2de-7775-4303-9ec5-866f19d9b2c0"


def test_only_safe_proof_types_are_allowed():
    assert set(ALLOWED_PROOF_TYPES) == {"image/jpeg", "image/png", "image/webp", "application/pdf"}
    assert "text/html" not in ALLOWED_PROOF_TYPES
