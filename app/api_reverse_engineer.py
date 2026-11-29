"""Safe analysis and client scaffolding for metadata-only HAR captures."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit

UUID_SEGMENT = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$", re.I)
HEX_SEGMENT = re.compile(r"^[0-9a-f]{24,}$", re.I)
MAX_HAR_ENTRIES = 40
MAX_ANALYZED_ENDPOINTS = 30
MAX_QUERY_PARAMETERS = 30


def _safe_url(value: Any) -> tuple[str, str, str, list[str]] | None:
    """Return safe host/path/url/query names; reject malformed or credential URLs."""
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        raw_url = value
        parsed = urlsplit(raw_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return None
        host = parsed.hostname.lower()
        if parsed.port:
            host = f"{host}:{parsed.port}"
        path_parts = []
        for segment in parsed.path.split("/"):
            if not segment:
                continue
            if segment.isdigit() or UUID_SEGMENT.fullmatch(segment) or HEX_SEGMENT.fullmatch(segment) or len(segment) >= 36:
                segment = "{id}"
            path_parts.append(segment[:100])
        path = "/" + "/".join(path_parts) if path_parts else "/"
        query_names = []
        for key, query_value in parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=100):
            if key[:120] not in query_names:
                query_names.append(key[:120])
        return parsed.scheme, host, path, raw_url[:1024], query_names[:MAX_QUERY_PARAMETERS]
    except (TypeError, ValueError):
        return None


def _infer_schema(value: Any, depth: int = 0) -> dict[str, Any]:
    """Infer a conservative JSON Schema from an observed sample."""
    if depth >= 8:
        return {}
    if value is None:
        return {"type": "null"}
    if isinstance(value, bool):
        return {"type": "boolean"}
    if isinstance(value, int):
        return {"type": "integer"}
    if isinstance(value, float):
        return {"type": "number"}
    if isinstance(value, str):
        return {"type": "string"}
    if isinstance(value, list):
        schema: dict[str, Any] = {"type": "array"}
        if value:
            schema["items"] = _infer_schema(value[0], depth + 1)
        return schema
    if isinstance(value, dict):
        properties = {}
        for key, item in list(value.items())[:100]:
            properties[str(key)[:120]] = _infer_schema(item, depth + 1)
        return {"type": "object", "properties": properties, "required": list(properties)}
    return {}


def _observed_body_schema(body: Any, mime: str) -> dict[str, Any] | None:
    if not isinstance(body, dict) or not isinstance(body.get("text"), str):
        return None
    if body.get("encoding") == "base64" or body.get("_adaTruncated"):
        return None
    raw = body["text"][:65536]
    if not raw:
        return None
    if "json" in mime.lower():
        try:
            return _infer_schema(json.loads(raw))
        except (ValueError, TypeError):
            return None
    if "x-www-form-urlencoded" in mime.lower():
        try:
            return _infer_schema(dict(parse_qsl(raw, keep_blank_values=True, max_num_fields=100)))
        except ValueError:
            return None
    if mime.lower().startswith("text/") or "xml" in mime.lower():
        return {"type": "string"}
    return None


def analyze_har(har: Any) -> dict[str, Any]:
    """Group endpoints and infer request/response schemas from captured HAR bodies."""
    if not isinstance(har, dict):
        return {"endpoints": [], "openapi": {"openapi": "3.1.0", "info": {"title": "Observed API", "version": "0.1.0"}, "paths": {}}, "warnings": ["HAR ausente ou inválido."]}
    log = har.get("log") if isinstance(har.get("log"), dict) else {}
    entries = log.get("entries") if isinstance(log.get("entries"), list) else []
    groups: dict[tuple[str, str, str, str], dict[str, Any]] = {}
    warnings = []
    for entry in entries[:MAX_HAR_ENTRIES]:
        if not isinstance(entry, dict):
            continue
        request = entry.get("request") if isinstance(entry.get("request"), dict) else {}
        response = entry.get("response") if isinstance(entry.get("response"), dict) else {}
        method = str(request.get("method") or "GET").upper()[:12]
        parsed = _safe_url(request.get("url"))
        if not parsed or not re.fullmatch(r"[A-Z]+", method):
            continue
        scheme, host, path, sample_url, query_names = parsed
        key = (scheme, host, method, path)
        item = groups.setdefault(key, {
            "scheme": scheme, "host": host, "method": method, "path": path, "sample_url": sample_url,
            "query_parameters": [], "status_codes": [], "mime_types": [],
            "resource_types": [], "calls": 0, "request_body_schemas": [],
            "request_body_mime": "application/json", "response_body_schemas": {},
        })
        item["calls"] += 1
        for name in query_names:
            if name not in item["query_parameters"] and len(item["query_parameters"]) < MAX_QUERY_PARAMETERS:
                item["query_parameters"].append(name)
        status = response.get("status")
        if isinstance(status, int) and 100 <= status <= 599 and status not in item["status_codes"]:
            item["status_codes"].append(status)
        request_post = request.get("postData") if isinstance(request.get("postData"), dict) else {}
        request_mime = str(request_post.get("mimeType") or "")
        request_schema = _observed_body_schema(request_post, request_mime)
        if request_schema and request_schema not in item["request_body_schemas"]:
            item["request_body_schemas"].append(request_schema)
            item["request_body_mime"] = request_mime or "application/json"
        response_content = response.get("content") if isinstance(response.get("content"), dict) else {}
        mime = str(response_content.get("mimeType") or "")
        if mime and mime not in item["mime_types"]:
            item["mime_types"].append(mime[:120])
        response_schema = _observed_body_schema(response_content, mime)
        if response_schema:
            response_key = f"{status or 'default'}:{mime or 'application/octet-stream'}"
            item["response_body_schemas"][response_key] = response_schema
        resource_type = entry.get("_resourceType")
        if isinstance(resource_type, str) and resource_type and resource_type not in item["resource_types"]:
            item["resource_types"].append(resource_type[:24])
    endpoints = sorted(groups.values(), key=lambda x: (x["host"], x["path"], x["method"]))[:MAX_ANALYZED_ENDPOINTS]
    if len(entries) > MAX_HAR_ENTRIES:
        warnings.append(f"A captura foi limitada aos primeiros {MAX_HAR_ENTRIES} eventos.")
    if not endpoints:
        warnings.append("Nenhum endpoint HTTP(S) válido foi encontrado na captura.")
    servers = []
    for endpoint in endpoints:
        server = endpoint["scheme"] + "://" + endpoint["host"]
        if server not in servers:
            servers.append(server)
    openapi_paths: dict[str, Any] = {}
    for endpoint in endpoints:
        path_item = openapi_paths.setdefault(endpoint["path"], {})
        responses = {}
        for status in (endpoint["status_codes"] or [200]):
            response_item: dict[str, Any] = {"description": "Observed response"}
            matching = [
                (key.split(":", 1)[1], schema)
                for key, schema in endpoint["response_body_schemas"].items()
                if key.startswith(f"{status}:")
            ]
            if matching:
                response_item["content"] = {mime: {"schema": schema} for mime, schema in matching}
            responses[str(status)] = response_item
        operation: dict[str, Any] = {
            "operationId": _operation_id(endpoint["method"], endpoint["path"]),
            "summary": f"{endpoint['method']} {endpoint['path']}",
            "parameters": [
                {"name": name, "in": "path", "required": True, "schema": {"type": "string"}}
                for name in re.findall(r"\{([^{}]+)\}", endpoint["path"])
            ] + [
                {"name": name, "in": "query", "required": False, "schema": {"type": "string"}}
                for name in endpoint["query_parameters"]
            ],
            "responses": responses,
            "x-ada-observed-calls": endpoint["calls"],
            "x-ada-observed-content-types": endpoint["mime_types"],
            "x-ada-request-body-schema-observed": bool(endpoint["request_body_schemas"]),
        }
        if endpoint["request_body_schemas"]:
            operation["requestBody"] = {
                "required": False,
                "content": {endpoint["request_body_mime"]: {"schema": endpoint["request_body_schemas"][0]}},
            }
        path_item[endpoint["method"].lower()] = operation
    openapi = {
        "openapi": "3.1.0",
        "info": {"title": "API observada pela ADA-M", "version": "0.1.0", "description": "Schemas inferidos a partir de corpos observados no HAR; valide antes de uso."},
        "servers": [{"url": value} for value in servers],
        "paths": openapi_paths,
    }
    return {"endpoints": endpoints, "openapi": openapi, "warnings": warnings}


def _operation_id(method: str, path: str) -> str:
    parts = re.findall(r"[A-Za-z0-9]+", path)
    suffix = "_".join(parts[-5:]) or "root"
    return re.sub(r"[^A-Za-z0-9_]", "_", f"{method.lower()}_{suffix}")[:80]


def generate_python_client(analysis: Any) -> str:
    """Generate inert stdlib client scaffolding; never executes or embeds credentials."""
    endpoints = analysis.get("endpoints", []) if isinstance(analysis, dict) else []
    endpoints = endpoints[:20] if isinstance(endpoints, list) else []
    hosts = sorted({(str(item.get("scheme") or "https"), str(item.get("host"))) for item in endpoints if isinstance(item, dict) and item.get("host")})
    default_base = (hosts[0][0] + "://" + hosts[0][1]) if hosts else "https://api.example.com"
    methods = []
    for index, endpoint in enumerate(endpoints, 1):
        if not isinstance(endpoint, dict):
            continue
        verb = str(endpoint.get("method") or "GET").upper()
        path = str(endpoint.get("path") or "/")
        if not path.startswith("/") or "://" in path or len(path) > 300:
            continue
        name = f"{_operation_id(verb, path)}_{index}"
        base_url = (str(endpoint.get("scheme") or "https") + "://" + str(endpoint.get("host")))
        methods.append(
            f"    def {name}(self, *, path_params=None, params=None, json_body=None, headers=None):\n"
            f"        path = {path!r}\n"
            f"        for key, value in (path_params or {{}}).items():\n"
            f"            path = path.replace('{{' + str(key) + '}}', quote(str(value), safe=''))\n"
            f"        return self.request({verb!r}, path, params=params, json_body=json_body, headers=headers, base_url={base_url!r})\n"
        )
    method_block = "\n".join(methods) if methods else "    pass\n"
    return f'''"""Generated by ADA-M from captured HAR traffic.
Review endpoint paths, schemas and credentials before use.
This file is scaffolding only and is not executed automatically.
"""
import json
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode, quote
from urllib.request import Request, urlopen


class ObservedAPIClient:
    def __init__(self, base_url={default_base!r}, timeout=20):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout

    def request(self, method, path, *, params=None, json_body=None, headers=None, base_url=None):
        if not path.startswith("/") or "://" in path:
            raise ValueError("path must be a relative API path")
        query = urlencode(params or {{}}, doseq=True)
        url = (base_url or self.base_url).rstrip("/") + path + (("?" + query) if query else "")
        request_headers = {{"Accept": "application/json"}}
        request_headers.update(headers or {{}})
        data = None
        if json_body is not None:
            data = json.dumps(json_body).encode("utf-8")
            request_headers.setdefault("Content-Type", "application/json")
        request = Request(url, data=data, headers=request_headers, method=method.upper())
        try:
            with urlopen(request, timeout=self.timeout) as response:
                body = response.read()
                content_type = response.headers.get("Content-Type", "")
                if "json" in content_type.lower():
                    return json.loads(body.decode("utf-8"))
                return body.decode("utf-8", errors="replace")
        except HTTPError as exc:
            detail = exc.read(4096).decode("utf-8", errors="replace")
            raise RuntimeError(f"API HTTP {{exc.code}}: {{detail}}") from exc
        except URLError as exc:
            raise RuntimeError(f"API connection failed: {{exc.reason}}") from exc

{method_block}
'''.rstrip() + "\n"
