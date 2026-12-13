from pydantic import ValidationError
import pytest

from app.pix_payments import (
    DEFAULT_PIX_KEY,
    MONTHLY_PRICE_CENTS,
    PixSettingsUpdate,
    PaymentDecision,
)


def test_default_monthly_pix_configuration():
    assert DEFAULT_PIX_KEY == "562cc2de-7775-4303-9ec5-866f19d9b2c0"
    assert MONTHLY_PRICE_CENTS == 2000


def test_pix_settings_validation():
    data = PixSettingsUpdate(pix_key=DEFAULT_PIX_KEY, pix_holder="Titular", instructions="Pague e envie o comprovante")
    assert data.pix_key == DEFAULT_PIX_KEY
    with pytest.raises(ValidationError):
        PixSettingsUpdate(pix_key="x")


def test_payment_decision_note_is_bounded():
    assert PaymentDecision(note="Conferido").note == "Conferido"
    with pytest.raises(ValidationError):
        PaymentDecision(note="x" * 501)
