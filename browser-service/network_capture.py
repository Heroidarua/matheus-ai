"""Full, bounded in-memory HAR capture for explicitly authorized ADA-M sessions."""
from __future__ import annotations

import base64
import time
from typing import Any
from urllib.parse import parse_qsl, urlsplit

MAX_NETWORK_EVENTS = 40
MAX_CAPTURE_BYTES = 8 * 1024 * 1024
MAX_BODY_BYTES = 512 * 1024
MAX_HEADER_COUNT = 120
MAX_HEADER_VALUE = 16 * 1024


def _headers(value: Any) -> list[dict[str, str]]:
    try:
        pairs = value.items()
    except Exception:
        return []
    result = []
    for key, item in list(pairs)[:MAX_HEADER_COUNT]:
        result.append({"name": str(key)[:200], "value": str(item)[:MAX_HEADER_VALUE]})
    return result


def _cookies(header_values: list[dict[str, str]], set_cookie: bool = False) -> list[dict[str, str]]:
    result = []
    for header in header_values:
        name = header["name"].lower()
        if (not set_cookie and name == "cookie") or (set_cookie and name == "set-cookie"):
            raw = header["value"]
            if set_cookie:
                first = raw.split(";", 1)[0]
                key, sep, value = first.partition("=")
                if sep:
                    result.append({"name": key.strip(), "value": value.strip()})
            else:
                for pair in raw.split(";"):
                    key, sep, value = pair.strip().partition("=")
                    if sep:
                        result.append({"name": key.strip(), "value": value.strip()})
    return result[:100]


def _body(data: bytes | None, content_type: str, session: Any) -> dict[str, Any] | None:
    if not data:
        return None
    available = MAX_CAPTURE_BYTES - session.network_capture_bytes
    if available <= 0:
        return {"size": len(data), "text": "", "_truncated": True}
    clipped = data[:min(MAX_BODY_BYTES, available)]
    session.network_capture_bytes += len(clipped)
    textual = any(token in content_type.lower() for token in (
        "text/", "json", "xml", "javascript", "x-www-form-urlencoded",
        "graphql", "sql", "yaml", "html"
    ))
    if textual:
        text = clipped.decode("utf-8", errors="replace")
        return {"size": len(data), "text": text, "_truncated": len(clipped) < len(data)}
    return {
        "size": len(data),
        "text": base64.b64encode(clipped).decode("ascii"),
        "encoding": "base64",
        "_truncated": len(clipped) < len(data),
    }


def _query(url: str) -> list[dict[str, str]]:
    try:
        parsed = urlsplit(url)
        return [{"name": key, "value": value} for key, value in parse_qsl(parsed.query, keep_blank_values=True)][:200]
    except ValueError:
        return []


def record_network_request(session: Any, request: Any) -> None:
    """Record full request URL, headers, cookies and body within in-memory caps."""
    if not session.network_capture_enabled or len(session.network_events) >= MAX_NETWORK_EVENTS:
        return
    if getattr(request, "resource_type", "") not in {"document", "xhr", "fetch"}:
        return
    url = str(getattr(request, "url", ""))[:8192]
    headers = _headers(getattr(request, "headers", {}))
    content_type = next((h["value"] for h in headers if h["name"].lower() == "content-type"), "")
    try:
        post_data = getattr(request, "post_data_buffer", None)
    except Exception:
        post_data = None
    body = _body(post_data, content_type, session) if post_data else None
    event = {
        "startedDateTime": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "method": str(getattr(request, "method", "GET"))[:16].upper(),
        "url": url,
        "queryString": _query(url),
        "requestHeaders": headers,
        "requestCookies": _cookies(headers),
        "requestBody": body,
        "requestBodySize": len(post_data) if post_data else 0,
        "resourceType": str(getattr(request, "resource_type", ""))[:24],
        "status": 0,
        "mimeType": "",
        "responseHeaders": [],
        "responseCookies": [],
        "responseBody": None,
        "responseBodySize": -1,
        "redirectURL": "",
    }
    session.network_events.append(event)
    session.network_request_index[id(request)] = event


async def record_network_response(session: Any, request: Any) -> None:
    """Attach response headers, cookies, redirect and response body."""
    event = session.network_request_index.get(id(request))
    if event is None:
        return
    try:
        try:
            complete_request_headers = await request.all_headers()
            event["requestHeaders"] = _headers(complete_request_headers)
            event["requestCookies"] = _cookies(event["requestHeaders"])
            request_content_type = str(complete_request_headers.get("content-type", ""))
            request_body = getattr(request, "post_data_buffer", None)
            if request_body and event["requestBody"] is None:
                event["requestBody"] = _body(request_body, request_content_type, session)
                event["requestBodySize"] = len(request_body)
        except Exception:
            pass
        response = await request.response()
        if response is not None:
            event["status"] = int(response.status)
            headers = await response.all_headers()
            serialized = _headers(headers)
            event["responseHeaders"] = serialized
            event["responseCookies"] = _cookies(serialized, set_cookie=True)
            content_type = str(headers.get("content-type", ""))
            event["mimeType"] = content_type.split(";", 1)[0][:200]
            event["redirectURL"] = str(headers.get("location", ""))[:8192]
            try:
                body = await response.body()
            except Exception:
                body = None
            event["responseBodySize"] = len(body) if body is not None else -1
            event["responseBody"] = _body(body, content_type, session) if body else None
    except Exception:
        pass
    finally:
        session.network_request_index.pop(id(request), None)


def build_network_har(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Build HAR 1.2 with captured request/response data."""
    entries = []
    for event in events[:MAX_NETWORK_EVENTS]:
        request = {
            "method": event["method"], "url": event["url"], "httpVersion": "HTTP/1.1",
            "cookies": event["requestCookies"], "headers": event["requestHeaders"],
            "queryString": event["queryString"], "headersSize": -1,
            "bodySize": event["requestBodySize"],
        }
        if event["requestBody"] is not None:
            body = event["requestBody"]
            request["postData"] = {
                "mimeType": next((h["value"] for h in event["requestHeaders"] if h["name"].lower() == "content-type"), "application/octet-stream"),
                "text": body["text"],
            }
            if body.get("encoding"):
                request["postData"]["encoding"] = body["encoding"]
            if body.get("_truncated"):
                request["postData"]["_adaTruncated"] = True
        response_content = {
            "size": event["responseBodySize"], "mimeType": event["mimeType"],
        }
        if event["responseBody"] is not None:
            response_content["text"] = event["responseBody"]["text"]
            if event["responseBody"].get("encoding"):
                response_content["encoding"] = event["responseBody"]["encoding"]
            if event["responseBody"].get("_truncated"):
                response_content["_adaTruncated"] = True
        entries.append({
            "startedDateTime": event["startedDateTime"], "time": -1,
            "request": request,
            "response": {
                "status": event["status"], "statusText": "", "httpVersion": "HTTP/1.1",
                "cookies": event["responseCookies"], "headers": event["responseHeaders"],
                "content": response_content, "redirectURL": event["redirectURL"],
                "headersSize": -1, "bodySize": event["responseBodySize"],
            },
            "cache": {}, "timings": {"send": -1, "wait": -1, "receive": -1},
            "_resourceType": event["resourceType"],
        })
    return {"log": {"version": "1.2", "creator": {"name": "ADA-M Browser Service", "version": "1.1"}, "entries": entries}}
