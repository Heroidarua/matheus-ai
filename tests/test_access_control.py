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


# Regressões de autorização: a sessão do painel ADM não concede acesso ao chat.
from datetime import datetime, timedelta, timezone

from fastapi import HTTPException, Request

import app.access_control as access_control


class _FakeCursor:
    def __init__(self, *, account=None, subscription=None, global_enabled=True, enforced=True):
        self.account = account
        self.subscription = subscription
        self.global_enabled = global_enabled
        self.enforced = enforced
        self.query = ""

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, query, params=None):
        self.query = " ".join(query.split())

    def fetchone(self):
        if self.query.startswith("SELECT global_chat_enabled"):
            return (self.global_enabled, self.enforced, datetime.now(timezone.utc))
        if self.query.startswith("SELECT email,status FROM ada_m_accounts"):
            return self.account
        if self.query.startswith("SELECT status,expires_at FROM ada_m_subscriptions"):
            return self.subscription
        return None


class _FakeConnection:
    def __init__(self, cursor):
        self.fake_cursor = cursor

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def cursor(self):
        return self.fake_cursor

    def close(self):
        pass


def _request(session):
    return Request({
        "type": "http",
        "method": "POST",
        "path": "/api/chat",
        "headers": [],
        "session": session,
        "client": ("127.0.0.1", 12345),
        "server": ("testserver", 80),
        "scheme": "https",
        "query_string": b"",
    })


def _use_fake_db(monkeypatch, *, account=None, subscription=None, global_enabled=True, enforced=True):
    cursor = _FakeCursor(
        account=account,
        subscription=subscription,
        global_enabled=global_enabled,
        enforced=enforced,
    )
    monkeypatch.setattr(access_control, "_db", lambda: _FakeConnection(cursor))


def test_admin_session_without_account_cannot_bypass_chat_subscription(monkeypatch):
    _use_fake_db(monkeypatch)
    request = _request({"ada_notifications_admin": True})

    with pytest.raises(HTTPException) as exc:
        access_control.require_chat_access(request)

    assert exc.value.status_code == 401


def test_admin_session_cannot_bypass_suspended_account(monkeypatch):
    expiry = datetime.now(timezone.utc) + timedelta(days=30)
    _use_fake_db(
        monkeypatch,
        account=("suspended@example.com", "suspended"),
        subscription=("active", expiry),
    )
    request = _request({
        "ada_notifications_admin": True,
        "ada_account_id": "a" * 32,
    })

    with pytest.raises(HTTPException) as exc:
        access_control.require_chat_access(request)

    assert exc.value.status_code == 402


def test_admin_session_with_active_paid_account_can_use_chat(monkeypatch):
    expiry = datetime.now(timezone.utc) + timedelta(days=30)
    _use_fake_db(
        monkeypatch,
        account=("active@example.com", "active"),
        subscription=("active", expiry),
    )
    request = _request({
        "ada_notifications_admin": True,
        "ada_account_id": "a" * 32,
    })

    access_control.require_chat_access(request)


def test_disabled_global_chat_blocks_admin_session_too(monkeypatch):
    _use_fake_db(monkeypatch, global_enabled=False)
    request = _request({"ada_notifications_admin": True})

    with pytest.raises(HTTPException) as exc:
        access_control.require_chat_access(request)

    assert exc.value.status_code == 503
