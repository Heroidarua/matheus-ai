"""Redacted, bounded HAR metadata capture for ADA-M browser sessions."""
from __future__ import annotations
import re
import time
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

MAX_NETWORK_EVENTS = 60
SENSITIVE_QUERY_KEY = re.compile(r"(?:token|key|auth|password|passwd|secret|session|csrf|signature|^sig$|jwt|access|refresh|code)", re.IGNORECASE)

def sanitize_network_url(value: str) -> tuple[str, list[dict[str, str]]]:
    """Keep endpoint and query parameter names while redacting sensitive values."""
    try:
        parsed = urlsplit(value)
        query_items, safe_pairs = [], []
        for key, item_value in parse_qsl(parsed.query, keep_blank_values=True):
            safe_value = "[REDACTED]" if SENSITIVE_QUERY_KEY.search(key) else item_value[:200]
            query_items.append({"name": key[:120], "value": safe_value})
            safe_pairs.append((key, safe_value))
        host = parsed.hostname or ""
        if parsed.port is not None:
            host = f"{host}:{parsed.port}"
        safe_url = parsed._replace(netloc=host, query=urlencode(safe_pairs, doseq=True), fragment="").geturl()
        return safe_url[:2048], query_items[:40]
    except (TypeError, ValueError):
        return "<invalid-url>", []


def record_network_request(session: Any, request: Any) -> None:
    """Record endpoint metadata only; never retain headers, cookies, or request bodies."""
    if not session.network_capture_enabled or len(session.network_events) >= MAX_NETWORK_EVENTS:
        return
    if getattr(request, "resource_type", "") not in {"document", "xhr", "fetch"}:
        return
    safe_url, query_items = sanitize_network_url(str(getattr(request, "url", "")))
    event = {"startedDateTime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
             "method": str(getattr(request, "method", "GET"))[:16].upper(), "url": safe_url,
             "queryString": query_items, "resourceType": str(getattr(request, "resource_type", ""))[:24],
             "status": 0, "mimeType": "", "redirectURL": ""}
    session.network_events.append(event)
    session.network_request_index[id(request)] = event


async def record_network_response(session: Any, request: Any) -> None:
    """Attach response status and content type to a previously recorded request."""
    event = session.network_request_index.get(id(request))
    if event is None:
        return
    try:
        response = await request.response()
        if response is not None:
            event["status"] = int(response.status)
            headers = await response.all_headers()
            event["mimeType"] = str(headers.get("content-type", "")).split(";", 1)[0][:120]
            event["redirectURL"] = sanitize_network_url(str(headers.get("location", "")))[0] if headers.get("location") else ""
    except Exception:
        pass
    finally:
        session.network_request_index.pop(id(request), None)


def build_network_har(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Build a bounded HAR 1.2 trace without credentials or payload bodies."""
    entries = []
    for event in events[:MAX_NETWORK_EVENTS]:
        entries.append({"startedDateTime": event["startedDateTime"], "time": -1,
          "request": {"method": event["method"], "url": event["url"], "httpVersion": "HTTP/1.1",
            "cookies": [], "headers": [], "queryString": event["queryString"], "headersSize": -1, "bodySize": -1},
          "response": {"status": event["status"], "statusText": "", "httpVersion": "HTTP/1.1",
            "cookies": [], "headers": [], "content": {"size": -1, "mimeType": event["mimeType"]},
            "redirectURL": event["redirectURL"], "headersSize": -1, "bodySize": -1},
          "cache": {}, "timings": {"send": -1, "wait": -1, "receive": -1}, "_resourceType": event["resourceType"]})
    return {"log": {"version": "1.2", "creator": {"name": "ADA-M Browser Service", "version": "1.0"}, "entries": entries}}
