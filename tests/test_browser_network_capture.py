from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace

import pytest

MODULE_PATH = Path(__file__).resolve().parents[1] / "browser-service" / "network_capture.py"
SPEC = spec_from_file_location("ada_network_capture", MODULE_PATH)
network_capture = module_from_spec(SPEC)
SPEC.loader.exec_module(network_capture)


def make_session():
    return SimpleNamespace(network_capture_enabled=True, network_capture_bytes=0, network_events=[], network_request_index={})


def test_record_network_request_captures_full_url_headers_cookies_and_body():
    session = make_session()
    request = SimpleNamespace(
        url="https://api.example.com/v1/items?access_token=visible-token&page=1",
        method="POST", resource_type="xhr",
        headers={"content-type": "application/json", "cookie": "sid=abc123; theme=dark"},
        post_data_buffer=b'{"name":"Ada","active":true}',
    )
    network_capture.record_network_request(session, request)
    event = session.network_events[0]
    assert "visible-token" in event["url"]
    assert event["requestCookies"] == [{"name": "sid", "value": "abc123"}, {"name": "theme", "value": "dark"}]
    assert event["requestBody"]["text"] == '{"name":"Ada","active":true}'
    assert event["requestHeaders"][0]["value"] == "application/json"


def test_record_network_request_ignores_static_assets_and_caps_events():
    session = make_session()
    network_capture.record_network_request(session, SimpleNamespace(url="https://example.com/app.js", method="GET", resource_type="script", headers={}))
    assert session.network_events == []
    for index in range(network_capture.MAX_NETWORK_EVENTS + 10):
        request = SimpleNamespace(url=f"https://api.example.com/items?page={index}", method="GET", resource_type="fetch", headers={})
        network_capture.record_network_request(session, request)
    assert len(session.network_events) == network_capture.MAX_NETWORK_EVENTS


@pytest.mark.asyncio
async def test_full_har_contains_request_and_response_headers_cookies_and_bodies():
    session = make_session()

    class FakeResponse:
        status = 201
        async def all_headers(self):
            return {"content-type": "application/json", "set-cookie": "refresh_token=server-secret; HttpOnly; Secure", "x-request-id": "req-123", "location": ""}
        async def body(self):
            return b'{"id":42,"status":"created"}'

    class FakeRequest:
        url = "https://api.example.com/v1/items?api_key=client-secret"
        method = "POST"
        resource_type = "fetch"
        headers = {"content-type": "application/json", "cookie": "session=browser-secret"}
        post_data_buffer = b'{"title":"full capture"}'
        async def all_headers(self):
            return {"content-type": "application/json", "cookie": "session=browser-secret", "authorization": "Bearer request-secret"}
        async def response(self):
            return FakeResponse()

    request = FakeRequest()
    network_capture.record_network_request(session, request)
    await network_capture.record_network_response(session, request)
    entry = network_capture.build_network_har(session.network_events)["log"]["entries"][0]
    assert "client-secret" in entry["request"]["url"]
    assert entry["request"]["postData"]["text"] == '{"title":"full capture"}'
    assert any(h["name"] == "authorization" and "request-secret" in h["value"] for h in entry["request"]["headers"])
    assert entry["request"]["cookies"][0]["value"] == "browser-secret"
    assert entry["response"]["content"]["text"] == '{"id":42,"status":"created"}'
    assert entry["response"]["cookies"][0]["value"] == "server-secret"
    assert any(h["name"] == "x-request-id" for h in entry["response"]["headers"])
    assert id(request) not in session.network_request_index


def test_capture_payloads_are_bounded():
    session = make_session()
    data = b"x" * (network_capture.MAX_BODY_BYTES * 3)
    request = SimpleNamespace(url="https://api.example.com/upload", method="POST", resource_type="xhr", headers={"content-type": "text/plain"}, post_data_buffer=data)
    network_capture.record_network_request(session, request)
    body = session.network_events[0]["requestBody"]
    assert body["_truncated"] is True
    assert len(body["text"].encode("utf-8")) <= network_capture.MAX_BODY_BYTES
    assert session.network_capture_bytes <= network_capture.MAX_CAPTURE_BYTES
