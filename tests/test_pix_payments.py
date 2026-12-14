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



def _parse_emv(payload):
    fields = {}
    index = 0
    while index < len(payload):
        field_id = payload[index:index + 2]
        length = int(payload[index + 2:index + 4])
        value = payload[index + 4:index + 4 + length]
        assert len(value) == length
        fields[field_id] = value
        index += 4 + length
    return fields


def test_pix_copy_paste_contains_registered_key_amount_and_valid_crc():
    from app.pix_payments import build_pix_copy_paste, _pix_crc16

    payload = build_pix_copy_paste(DEFAULT_PIX_KEY)
    assert payload.endswith(_pix_crc16(payload[:-4]))
    assert payload[-4:] == _pix_crc16(payload[:-4])
    fields = _parse_emv(payload)
    assert fields["00"] == "01"
    assert fields["01"] == "11"
    assert fields["53"] == "986"
    assert fields["54"] == "20.00"
    assert fields["58"] == "BR"
    assert fields["59"] == "MATHEUS CARLOS MARINHO"
    assert fields["60"] == "MANAUS"
    merchant = _parse_emv(fields["26"])
    assert merchant["00"] == "br.gov.bcb.pix"
    assert merchant["01"] == DEFAULT_PIX_KEY
    assert _parse_emv(fields["62"])["05"] == "***"


def test_pix_copy_paste_rejects_unexpected_key():
    from app.pix_payments import build_pix_copy_paste

    with pytest.raises(ValueError):
        build_pix_copy_paste("chave-incorreta")
