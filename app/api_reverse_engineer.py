"""Safe analysis and client scaffolding for metadata-only HAR captures."""
from __future__ import annotations

import json
import re
from collections import defaultdict
from typing import Any
from urllib.parse import parse_qsl, quote, urlencode, urlsplit, urlunsplit

SENSITIVE_KEY = re.compile(
    r"(?:token|key|auth|password|passwd|secret|session|csrf|signature|^sig$|jwt|access|refresh|code)",
    re.IGNORECASE,
)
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
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return None
        if parsed.username or parsed.password:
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
        safe_pairs = []
        for key, value in parse_qsl(parsed.query, keep_blank_values=True, max_num_fields=100):
            safe_key = key[:120]
            safe_value = "[REDACTED]" if SENSITIVE_KEY.search(safe_key) else value[:120]
            safe_pairs.append((safe_key, safe_value))
            if safe_key not in query_names:
                query_names.append(safe_key)
        safe_url = urlunsplit((parsed.scheme, host, path, urlencode(safe_pairs[:MAX_QUERY_PARAMETERS]), ""))
        return parsed.scheme, host, path, safe_url[:1024], query_names[:MAX_QUERY_PARAMETERS]
    except (TypeError, ValueError):
        return None


def analyze_har(har: Any) -> dict[str, Any]:
    """Group observed HAR entries into endpoint patterns without inventing schemas."""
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
        scheme, host, path, safe_url, query_names = parsed
        key = (scheme, host, method, path)
        item = groups.setdefault(key, {
            "scheme": scheme, "host": host, "method": method, "path": path, "sample_url": safe_url,
            "query_parameters": [], "status_codes": [], "mime_types": [],
            "resource_types": [], "calls": 0,
        })
        item["calls"] += 1
        for name in query_names:
            if name not in item["query_parameters"] and len(item["query_parameters"]) < MAX_QUERY_PARAMETERS:
                item["query_parameters"].append(name)
        status = response.get("status")
        if isinstance(status, int) and 100 <= status <= 599 and status not in item["status_codes"]:
            item["status_codes"].append(status)
        mime = response.get("content", {}).get("mimeType") if isinstance(response.get("content"), dict) else None
        if isinstance(mime, str) and mime and mime not in item["mime_types"]:
            item["mime_types"].append(mime[:120])
        resource_type = entry.get("_resourceType")
        if isinstance(resource_type, str) and resource_type and resource_type not in item["resource_types"]:
            item["resource_types"].append(resource_type[:24])
    endpoints = sorted(groups.values(), key=lambda x: (x["host"], x["path"], x["method"]))[:MAX_ANALYZED_ENDPOINTS]
    if len(entries) > MAX_HAR_ENTRIES:
        warnings.append(f"A captura foi limitada aos primeiros {MAX_HAR_ENTRIES} eventos.")
    if not endpoints:
        warnings.append("Nenhum endpoint HTTP(S) válido foi encontrado na captura.")
    if endpoints:
        warnings.append("Corpos e cabeçalhos não foram capturados; schemas de request/response não podem ser inferidos.")
    servers = []
    for endpoint in endpoints:
        server = endpoint["scheme"] + "://" + endpoint["host"]
        if server not in servers:
            servers.append(server)
    openapi_paths: dict[str, Any] = {}
    for endpoint in endpoints:
        path_item = openapi_paths.setdefault(endpoint["path"], {})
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
            "responses": {
                str(status): {"description": "Observed response"}
                for status in (endpoint["status_codes"] or [200])
            },
            "x-ada-observed-calls": endpoint["calls"],
            "x-ada-observed-content-types": endpoint["mime_types"],
            "x-ada-request-body-schema-observed": False,
        }
        path_item[endpoint["method"].lower()] = operation
    openapi = {
        "openapi": "3.1.0",
        "info": {"title": "API observada pela ADA-M", "version": "0.1.0", "description": "Esqueleto inferido apenas de metadados HAR; valide schemas antes de uso."},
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
    return f'''"""Generated by ADA-M from redacted HAR metadata.
Review endpoint paths and schemas before use. No credentials are embedded.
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
