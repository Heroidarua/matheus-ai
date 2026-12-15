from app.pix_payments import ALLOWED_PROOF_TYPES, DEFAULT_PIX_KEY, MONTHLY_PRICE_CENTS, PROOF_SIGNATURES, build_pix_copy_paste, _crc16_ccitt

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


def test_pix_copy_paste_has_fixed_amount_and_merchant():
    payload = build_pix_copy_paste()
    assert "540520.00" in payload
    assert "5802BR" in payload
    assert "5915MATHEUS MARINHO" in payload
    assert "6006MANAUS" in payload
    assert "562cc2de-7775-4303-9ec5-866f19d9b2c0" in payload
    assert payload.endswith(_crc16_ccitt(payload[:-4]))
    assert "6304" in payload
