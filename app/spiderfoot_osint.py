"""Integração local da ADA-M com o SpiderFoot OSS via API web local.

O SpiderFoot OSS não oferece a API REST do produto HX; esta integração usa
os endpoints JSON da interface web, que deve permanecer vinculada ao loopback.
"""
from __future__ import annotations

import asyncio
import ipaddress
import os
import re
from urllib.parse import urlparse

import httpx


SPIDERFOOT_URL = os.getenv("SPIDERFOOT_URL", "http://127.0.0.1:5001").strip().rstrip("/")
SPIDERFOOT_ENABLED = os.getenv("SPIDERFOOT_ENABLED", "false").strip().lower() in {"1", "true", "yes", "on"}
SPIDERFOOT_USERNAME = os.getenv("SPIDERFOOT_USERNAME", "").strip()
SPIDERFOOT_PASSWORD = os.getenv("SPIDERFOOT_PASSWORD", "")
SCAN_TIMEOUT = max(30, min(int(os.getenv("SPIDERFOOT_SCAN_TIMEOUT", "180")), 300))
MAX_EVENTS = 80
MAX_EVENT_FIELD = 700

_INTENT = re.compile(
    r"\b(?:osint|investigue|investigar|investiga[cç][aã]o|reconhecimento|"
    r"subdom[ií]nios?|infraestrutura|mapear\s+(?:o\s+)?dom[ií]nio|"
    r"an[aá]lise\s+(?:do\s+)?(?:dom[ií]nio|ip)|"
    r"pesquise\s+(?:os?\s+)?(?:dom[ií]nio|subdom[ií]nios?|infraestrutura|informa[cç][oõ]es\s+t[eé]cnicas)|"
    r"busque\s+(?:subdom[ií]nios?|infraestrutura)|mapeie\s+(?:o\s+)?dom[ií]nio|footprint)\b",
    re.IGNORECASE,
)
_DOMAIN = re.compile(
    r"(?=.{1,253}$)(?:[a-zA-Z0-9](?:[a-zA-Z0-9-]{0,61}[a-zA-Z0-9])?\.)+[a-zA-Z]{2,63}\.?$"
)


def is_spiderfoot_configured() -> bool:
    """True only when enabled, authenticated, and the API points to loopback."""
    if not SPIDERFOOT_ENABLED or not SPIDERFOOT_USERNAME or not SPIDERFOOT_PASSWORD:
        return False
    parsed = urlparse(SPIDERFOOT_URL)
    try:
        port = parsed.port
    except ValueError:
        return False
    return (
        parsed.scheme == "http"
        and parsed.hostname in {"127.0.0.1", "localhost", "::1"}
        and port in {None, 5001}
        and parsed.path in {"", "/"}
        and not parsed.username
        and not parsed.password
    )


def normalize_spiderfoot_target(value: str) -> str:
    """Accept one public IP or DNS hostname, never a URL, CIDR, or local target."""
    raw = str(value or "").strip()
    if not raw or len(raw) > 2048:
        raise ValueError("Informe um domínio ou IP público válido.")
    candidate = raw if "://" in raw else "//" + raw
    parsed = urlparse(candidate)
    try:
        port = parsed.port
    except ValueError as exc:
        raise ValueError("Porta inválida no alvo.") from exc
    if parsed.username or parsed.password or port or parsed.path not in ("", "/") or parsed.query or parsed.fragment:
        raise ValueError("Informe somente o domínio ou IP, sem caminho, porta ou credenciais.")
    host = (parsed.hostname or "").rstrip(".").lower()
    if not host:
        raise ValueError("Alvo vazio ou inválido.")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        if not _DOMAIN.fullmatch(host):
            raise ValueError("O alvo deve ser um domínio público completo ou um IP público.")
        if host.endswith((".localhost", ".local", ".internal", ".test", ".invalid")):
            raise ValueError("Alvos locais ou reservados não são aceitos.")
        return host
    if not address.is_global:
        raise ValueError("O SpiderFoot aceita nesta integração somente IPs públicos.")
    return str(address)


def extract_spiderfoot_target(message: str) -> str | None:
    """Return a single unambiguous public host named in an OSINT request."""
    text = str(message or "")
    if not _INTENT.search(text):
        return None
    candidates = re.findall(
        r"(?i)(?:https?://)?(?:[a-z0-9-]+\\.)+[a-z]{2,63}|(?<![\\w.])(?:\\d{1,3}\\.){3}\\d{1,3}(?![\\w.])",
        text,
    )
    targets: set[str] = set()
    for candidate in candidates:
        try:
            targets.add(normalize_spiderfoot_target(candidate))
        except ValueError:
            continue
    return next(iter(targets)) if len(targets) == 1 else None


def is_spiderfoot_request(message: str) -> bool:
    """Recognize explicit OSINT/recon requests with exactly one public target."""
    return extract_spiderfoot_target(message) is not None


def is_authorized_spiderfoot_request(message: str) -> bool:
    """Require explicit ownership or permission from the target owner."""
    text = re.sub(r"\\s+", " ", str(message or "").strip().casefold())
    consent = re.search(
        r"\\b(meu site|minha aplica[cç][aã]o|minha vps|meu servidor|"
        r"meu dom[ií]nio|minha ada[- ]?m|meu projeto|meu reposit[oó]rio|"
        r"o site [eé] meu|o dom[ií]nio [eé] meu|site sob minha responsabilidade|"
        r"tenho autoriza[cç][aã]o|tenho consentimento|com consentimento expl[ií]cito|"
        r"autoriza[cç][aã]o expressa do propriet[aá]rio|consentimento do propriet[aá]rio|"
        r"sou o propriet[aá]rio|sou dono)\\b",
        text,
    )
    return bool(consent and extract_spiderfoot_target(message))


async def run_spiderfoot_scan(target: str) -> dict:
    """Run one bounded passive scan and return its confirmed SpiderFoot results."""
    try:
        clean_target = normalize_spiderfoot_target(target)
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}
    if not is_spiderfoot_configured():
        return {
            "ok": False,
            "error": "SpiderFoot não está habilitado, autenticado ou sua API não está vinculada ao loopback. Configure SPIDERFOOT_ENABLED, SPIDERFOOT_USERNAME e SPIDERFOOT_PASSWORD e mantenha o serviço em 127.0.0.1.",
        }

    timeout = httpx.Timeout(12.0, connect=3.0)
    auth = httpx.DigestAuth(SPIDERFOOT_USERNAME, SPIDERFOOT_PASSWORD)
    async with httpx.AsyncClient(timeout=timeout, follow_redirects=False, auth=auth) as client:
        try:
            started = await client.get(
                SPIDERFOOT_URL + "/startscan",
                params={
                    "scanname": "ADA-M OSINT " + clean_target,
                    "scantarget": clean_target,
                    "modulelist": "",
                    "typelist": "",
                    "usecase": "passive",
                },
                headers={"Accept": "application/json"},
            )
            started.raise_for_status()
            start_data = started.json()
            if not isinstance(start_data, list) or len(start_data) < 2 or start_data[0] != "SUCCESS":
                return {"ok": False, "error": "SpiderFoot não confirmou o início da investigação.", "detail": str(start_data)[:500]}
            scan_id = str(start_data[1])
            if not re.fullmatch(r"[A-Za-z0-9_-]{6,128}", scan_id):
                return {"ok": False, "error": "SpiderFoot retornou um identificador de investigação inválido."}

            status_data = []
            deadline = asyncio.get_running_loop().time() + SCAN_TIMEOUT
            while asyncio.get_running_loop().time() < deadline:
                status_response = await client.get(
                    SPIDERFOOT_URL + "/scanstatus", params={"id": scan_id}
                )
                status_response.raise_for_status()
                status_data = status_response.json()
                if isinstance(status_data, list) and len(status_data) > 5:
                    status = str(status_data[5])
                    if status in {"FINISHED", "ERROR-FAILED", "ABORTED", "ABORT-REQUESTED"}:
                        break
                await asyncio.sleep(2)
            else:
                return {
                    "ok": False,
                    "scan_id": scan_id,
                    "status": str(status_data[5]) if len(status_data) > 5 else "UNKNOWN",
                    "error": f"A investigação excedeu o limite de {SCAN_TIMEOUT} segundos. O registro permanece no SpiderFoot.",
                }

            status = str(status_data[5]) if len(status_data) > 5 else "UNKNOWN"
            if status != "FINISHED":
                return {"ok": False, "scan_id": scan_id, "status": status, "error": "SpiderFoot não concluiu a investigação com sucesso."}

            results_response = await client.get(
                SPIDERFOOT_URL + "/scaneventresults", params={"id": scan_id}
            )
            results_response.raise_for_status()
            raw_events = results_response.json()
            if not isinstance(raw_events, list):
                return {"ok": False, "scan_id": scan_id, "status": status, "error": "Formato inesperado nos resultados do SpiderFoot."}

            events = []
            for row in raw_events[:MAX_EVENTS]:
                if isinstance(row, list):
                    events.append([str(value)[:MAX_EVENT_FIELD] if value is not None else "" for value in row[:11]])
            return {
                "ok": True,
                "engine": "SpiderFoot OSS",
                "scan_id": scan_id,
                "target": clean_target,
                "status": status,
                "total_events": len(raw_events),
                "returned_events": len(events),
                "events": events,
                "note": "Varredura passiva. Cada evento mantém a ordem de campos retornada pelo endpoint JSON do SpiderFoot; consulte o painel local para a visualização completa.",
            }
        except (httpx.HTTPError, ValueError, TypeError) as exc:
            return {"ok": False, "error": f"Falha ao consultar SpiderFoot ({type(exc).__name__}). Verifique o serviço local e seus logs."}
