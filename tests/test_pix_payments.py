from app.pix_payments import ALLOWED_PROOF_TYPES, DEFAULT_PIX_KEY, MONTHLY_PRICE_CENTS, PROOF_SIGNATURES

def test_monthly_price_is_twenty_reais():
    assert MONTHLY_PRICE_CENTS == 2000

def test_pix_key_is_configured():
    assert DEFAULT_PIX_KEY == "562cc2de-7775-4303-9ec5-866f19d9b2c0"

def test_only_image_proofs_are_allowed():
    assert set(ALLOWED_PROOF_TYPES) == {"image/jpeg", "image/png", "image/webp"}
    assert "application/pdf" not in ALLOWED_PROOF_TYPES

def test_proof_signatures_reject_non_images():
    assert PROOF_SIGNATURES["image/jpeg"](bytes.fromhex("ffd8ff") + b"fake")
    assert PROOF_SIGNATURES["image/png"](bytes.fromhex("89504e470d0a1a0a") + b"rest")
    assert PROOF_SIGNATURES["image/webp"](b"RIFFxxxxWEBPrest")
    assert not PROOF_SIGNATURES["image/png"](b"%PDF-1.7")
    assert not PROOF_SIGNATURES["image/jpeg"](b"not an image")
