from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
import pytest
from types import SimpleNamespace

MODULE_PATH = Path(__file__).resolve().parents[1] / "browser-service" / "network_capture.py"
SPEC = spec_from_file_location("ada_network_capture", MODULE_PATH)
network_capture = module_from_spec(SPEC)
SPEC.loader.exec_module(network_capture)


def make_session():
    return SimpleNamespace(network_capture_enabled=True, network_events=[], network_request_index={})


def test_sanitize_network_url_redacts_secrets_and_keeps_endpoint_parameters():
    url, params = network_capture.sanitize_network_url(
        "https://api.example.com:8443/v1/items?page=2&access_token=super-secret&sort=desc#fragment"
    )
    assert url.startswith("https://api.example.com:8443/v1/items?")
    assert "super-secret" not in url
    assert "fragment" not in url
    assert {item["name"]: item["value"] for item in params}["access_token"] == "[REDACTED]"
    assert {item["name"]: item["value"] for item in params}["page"] == "2"


def test_record_network_request_ignores_static_assets_and_caps_events():
    session = make_session()
    network_capture.record_network_request(session, SimpleNamespace(url="https://example.com/app.js", method="GET", resource_type="script"))
    assert session.network_events == []
    for index in range(network_capture.MAX_NETWORK_EVENTS + 10):
        request = SimpleNamespace(url=f"https://api.example.com/items?page={index}", method="GET", resource_type="fetch")
        network_capture.record_network_request(session, request)
    assert len(session.network_events) == network_capture.MAX_NETWORK_EVENTS


def test_build_har_contains_metadata_only_and_no_credentials_or_bodies():
    session = make_session()
    request = SimpleNamespace(url="https://api.example.com/v1/items?api_key=private&page=1", method="POST", resource_type="xhr")
    network_capture.record_network_request(session, request)
    har = network_capture.build_network_har(session.network_events)
    entry = har["log"]["entries"][0]
    assert har["log"]["version"] == "1.2"
    assert entry["request"]["method"] == "POST"
    assert "private" not in entry["request"]["url"]
    assert entry["request"]["headers"] == []
    assert entry["request"]["cookies"] == []
    assert entry["request"]["bodySize"] == -1
    assert entry["response"]["content"]["mimeType"] == ""


@pytest.mark.asyncio
async def test_record_network_response_captures_status_and_redacts_redirect_location():
    session = make_session()
    class FakeResponse:
        status = 302

        async def all_headers(self):
            return {"content-type": "application/json", "location": "https://example.com/login?access_token=private"}

    class FakeRequest:
        url = "https://api.example.com/start"
        method = "GET"
        resource_type = "xhr"

        async def response(self):
            return FakeResponse()

    request = FakeRequest()
    network_capture.record_network_request(session, request)
    await network_capture.record_network_response(session, request)
    event = session.network_events[0]
    assert event["status"] == 302
    assert event["mimeType"] == "application/json"
    assert "private" not in event["redirectURL"]
    assert id(request) not in session.network_request_index
