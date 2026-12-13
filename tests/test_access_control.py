from app.access_control import Credentials, GrantSubscription, _hash_password, _verify_password
from pydantic import ValidationError
import pytest


def test_password_hash_uses_unique_salts_and_verifies():
    first = _hash_password("senha-segura-com-mais-dez")
    second = _hash_password("senha-segura-com-mais-dez")
    assert first != second
    assert _verify_password("senha-segura-com-mais-dez", first)
    assert not _verify_password("senha-incorreta", first)


def test_password_hash_rejects_unknown_format():
    assert not _verify_password("anything", "plain$text$hash")


def test_credentials_require_long_password():
    with pytest.raises(ValidationError):
        Credentials(email="user@example.com", password="short")


def test_subscription_grant_limits_duration():
    assert GrantSubscription(account_id="a" * 32, days=30).days == 30
    with pytest.raises(ValidationError):
        GrantSubscription(account_id="a" * 32, days=0)
    with pytest.raises(ValidationError):
        GrantSubscription(account_id="a" * 32, days=3661)
