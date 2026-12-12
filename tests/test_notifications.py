from fastapi import HTTPException
import pytest

from app.notifications import _safe_target, _validate_endpoint


@pytest.mark.parametrize("endpoint", [
    "https://fcm.googleapis.com/fcm/send/example",
    "https://updates.push.services.mozilla.com/wpush/v2/example",
    "https://web.push.apple.com/example",
])
def test_known_push_endpoints_are_accepted(endpoint):
    _validate_endpoint(endpoint)


@pytest.mark.parametrize("endpoint", [
    "http://fcm.googleapis.com/fcm/send/example",
    "https://fcm.googleapis.com.attacker.invalid/example",
    "https://127.0.0.1/admin",
    "https://user:pass@fcm.googleapis.com/example",
])
def test_untrusted_push_endpoints_are_rejected(endpoint):
    with pytest.raises(HTTPException):
        _validate_endpoint(endpoint)


@pytest.mark.parametrize("target", ["/", "/sobre", "/?source=pwa", "/api/notifications/announcements"])
def test_internal_notification_targets_are_accepted(target):
    assert _safe_target(target)


@pytest.mark.parametrize("target", ["//attacker.invalid", "https://attacker.invalid", "/\\\\attacker.invalid"])
def test_external_notification_targets_are_rejected(target):
    assert not _safe_target(target)
