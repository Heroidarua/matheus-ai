"""Isolated Chromium browser service for ADA-M.

The service accepts only authenticated, allow-listed browser actions. Every
browser session gets its own isolated Playwright context and is keyed by the
opaque ADA-M server-side session identifier.
"""
from __future__ import annotations

import asyncio
import base64
import hmac
import ipaddress
import logging
import os
import uuid
import re
import socket
import time
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field
from playwright.async_api import Browser, BrowserContext, Page, async_playwright

logger = logging.getLogger("ada_browser.audit")
API_KEY = os.getenv("ADA_BROWSER_API_KEY", "").strip()
# Each chat receives an isolated BrowserContext. Keep a practical default and
# allow operators to raise it according to available VPS memory.
MAX_SESSIONS = max(1, min(int(os.getenv("BROWSER_MAX_SESSIONS", "20")), 100))
MAX_TABS = max(1, min(int(os.getenv("BROWSER_MAX_TABS", "1")), 4))
SESSION_TTL = max(60, min(int(os.getenv("BROWSER_SESSION_TTL", "1800")), 86400))
ACTION_TIMEOUT_MS = max(3000, min(int(os.getenv("BROWSER_ACTION_TIMEOUT_MS", "15000")), 30000))
MAX_TEXT_CHARS = 12000
MAX_NETWORK_EVENTS = 120
SENSITIVE_QUERY_KEY = re.compile(r"(?:token|key|auth|password|passwd|secret|session|csrf|signature|^sig$|jwt|access|refresh|code)", re.IGNORECASE)
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{20,128}$")


@dataclass
class BrowserSession:
    context: BrowserContext
    pages: list[Page] = field(default_factory=list)
    active_page: int = 0
    last_used: float = field(default_factory=time.monotonic)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    network_capture_enabled: bool = False
    network_events: list[dict[str, Any]] = field(default_factory=list)
    network_request_index: dict[int, dict[str, Any]] = field(default_factory=dict)


sessions: dict[str, BrowserSession] = {}
sessions_lock = asyncio.Lock()
browser: Browser | None = None
playwright = None


class BrowserAction(BaseModel):
    session_id: str = Field(min_length=20, max_length=128)
    action: str = Field(min_length=2, max_length=24)
    url: str | None = Field(default=None, max_length=2048)
    selector: str | None = Field(default=None, max_length=1000)
    text: str | None = Field(default=None, max_length=5000)
    value: str | None = Field(default=None, max_length=2000)
    key: str | None = Field(default=None, max_length=40)
    tab: int | None = Field(default=None, ge=0, le=7)
    index: int | None = Field(default=None, ge=0, le=79)
    full_page: bool = False
    delta_y: int = Field(default=700, ge=-3000, le=3000)


def build_scroll_evidence(requested_delta_y: int, before: float, after: float, visible_text: str) -> dict[str, Any]:
    """Build explicit evidence distinguishing a requested wheel action from actual page movement."""
    actual_delta_y = after - before
    return {
        "requested_delta_y": requested_delta_y,
        "scroll_y_before": before,
        "scroll_y_after": after,
        "actual_delta_y": actual_delta_y,
        "scrolled": actual_delta_y != 0,
        "visible_text": visible_text[:5000],
    }


async def is_public_url(value: str) -> bool:
    """Reject non-HTTP URLs, credentials, local names, and non-public DNS targets."""
    try:
        parsed = urlsplit(value)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            return False
        if parsed.username or parsed.password or parsed.port not in (None, 80, 443, 8080, 8443):
            return False
        host = parsed.hostname.rstrip(".").lower()
        if host == "localhost" or host.endswith((".localhost", ".local", ".internal", ".test")):
            return False
        try:
            addresses = [ipaddress.ip_address(host)]
        except ValueError:
            # Chromium aceita algumas formas abreviadas/numéricas de IPv4 que
            # ipaddress não interpreta como endereço literal; não permita que
            # esses valores sejam tratados como nomes DNS públicos.
            if re.fullmatch(r"(?:[0-9]+|0x[0-9a-f]+|[0-9.]+)", host):
                return False
            loop = asyncio.get_running_loop()
            infos = await loop.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
            addresses = [ipaddress.ip_address(info[4][0]) for info in infos]
        return bool(addresses) and all(address.is_global for address in addresses)
    except (ValueError, OSError, socket.gaierror):
        return False


async def guard_request(route) -> None:
    request_url = route.request.url
    # Permite apenas fontes incorporadas em data URI; outros esquemas continuam
    # bloqueados para preservar a proteção contra acesso a recursos locais.
    embedded_font = (
        route.request.resource_type == "font"
        and bool(re.match(
            r"^data:(?:font/(?:woff2?|ttf|otf)|application/(?:font-woff|vnd\.ms-fontobject))(?:;|,)",
            request_url,
            re.IGNORECASE,
        ))
    )
    if embedded_font:
        await route.continue_()
        return
    if not await is_public_url(request_url):
        await route.abort("blockedbyclient")
        return
    await route.continue_()


async def _cleanup_expired_locked() -> None:
    """Remove sessões expiradas sem interromper uma ação ainda em andamento."""
    now = time.monotonic()
    expired = [
        (key, value)
        for key, value in sessions.items()
        if now - value.last_used > SESSION_TTL and not value.lock.locked()
    ]
    for key, item in expired:
        if sessions.get(key) is not item or item.lock.locked():
            continue
        await item.lock.acquire()
        try:
            if sessions.get(key) is item and now - item.last_used > SESSION_TTL:
                sessions.pop(key, None)
                try:
                    await item.context.close()
                except Exception:
                    logger.warning("expired_browser_session_close_failed")
        finally:
            item.lock.release()


async def cleanup_expired() -> None:
    async with sessions_lock:
        await _cleanup_expired_locked()


async def _track_new_page(session: BrowserSession, page: Page) -> None:
    if page in session.pages:
        return
    if len(session.pages) >= MAX_TABS:
        await page.close()
        return
    page.set_default_timeout(ACTION_TIMEOUT_MS)
    session.pages.append(page)
    session.active_page = len(session.pages) - 1


async def create_session(session_id: str) -> BrowserSession:
    """Create a context atomically, reclaiming the least-recently-used idle one."""
    if browser is None:
        raise HTTPException(status_code=503, detail="Navegador ainda não inicializado.")

    async with sessions_lock:
        await _cleanup_expired_locked()

        existing = sessions.get(session_id)
        if existing is not None:
            return existing

        if len(sessions) >= MAX_SESSIONS:
            candidates = sorted(sessions.items(), key=lambda item: item[1].last_used)
            reclaimed = False
            for old_id, old_session in candidates:
                if old_session.lock.locked():
                    continue
                await old_session.lock.acquire()
                try:
                    if sessions.get(old_id) is not old_session:
                        continue
                    sessions.pop(old_id, None)
                    try:
                        await old_session.context.close()
                    except Exception:
                        logger.warning("idle_browser_session_close_failed")
                    logger.info("browser_session_reclaimed reason=capacity")
                    reclaimed = True
                    break
                finally:
                    old_session.lock.release()

            if not reclaimed:
                raise HTTPException(
                    status_code=429,
                    detail="Todas as sessões do navegador estão em uso. Aguarde uma ação terminar e tente novamente.",
                    headers={"Retry-After": "3"},
                )

        context = await browser.new_context(
            viewport={"width": 1365, "height": 900},
            locale="pt-BR",
            timezone_id="America/Manaus",
            accept_downloads=False,
            service_workers="block",
        )
        await context.route("**/*", guard_request)
        page = await context.new_page()
        page.set_default_timeout(ACTION_TIMEOUT_MS)
        session = BrowserSession(context=context, pages=[page])
        context.on("request", lambda request: record_network_request(session, request))
        context.on("requestfinished", lambda request: asyncio.create_task(record_network_response(session, request)))
        context.on("requestfailed", lambda request: session.network_request_index.pop(id(request), None))
        context.on("page", lambda new_page: asyncio.create_task(_track_new_page(session, new_page)))
        sessions[session_id] = session
        return session


def is_readable_content_type(value: str | None) -> bool:
    """Only expose human-readable page bodies to the agent; never leak binary bytes."""
    content_type = (value or "").split(";", 1)[0].strip().lower()
    return content_type in {
        "text/html", "text/plain", "application/xhtml+xml",
        "application/json", "application/ld+json"
    }


async def extract_page_content(page: Page) -> dict[str, Any]:
    """Extrai conteúdo visível e útil, sem scripts, estilos, navegação ou texto técnico."""
    return await page.evaluate(r"""() => {
        const preferred = document.querySelector("main, [role='main'], article");
        const root = preferred || document.body;
        if (!root) return {title: document.title || "", text: "", headings: [], links: []};

        const clone = root.cloneNode(true);
        const originals = [root, ...root.querySelectorAll("*")];
        const copies = [clone, ...clone.querySelectorAll("*")];

        clone.querySelectorAll(
          "script, style, noscript, template, svg, canvas, iframe, object, embed, nav, footer, aside, form, [hidden], [aria-hidden='true']"
        ).forEach(el => el.remove());
        if (!preferred) clone.querySelectorAll("header").forEach(el => el.remove());

        for (let i = Math.min(originals.length, copies.length) - 1; i >= 0; i--) {
          const original = originals[i];
          const copy = copies[i];
          if (!copy || !copy.isConnected) continue;
          const style = window.getComputedStyle(original);
          if (style.display === "none" || style.visibility === "hidden" ||
              style.opacity === "0" || original.getAttribute("aria-hidden") === "true") {
            copy.remove();
          }
        }

        const clean = value => (value || "").replace(/\u00a0/g, " ")
          .replace(/[ \t]+/g, " ").replace(/\s+([,.;:!?])/g, "$1").trim();
        const raw = clone.innerText || clone.textContent || "";
        const lines = raw.split(/\n+/).map(clean).filter(Boolean);
        const uniqueLines = [];
        const seen = new Set();
        for (const line of lines) {
          if (line.length < 2 || line.length > 1200) continue;
          const key = line.toLocaleLowerCase();
          if (seen.has(key)) continue;
          seen.add(key);
          uniqueLines.push(line);
        }

        const headings = [...clone.querySelectorAll("h1, h2, h3")]
          .map(el => clean(el.innerText || el.textContent))
          .filter((value, index, list) => value && list.indexOf(value) === index)
          .slice(0, 40);

        const links = [];
        const seenLinks = new Set();
        for (const a of root.querySelectorAll("a[href]")) {
          const style = window.getComputedStyle(a);
          if (style.display === "none" || style.visibility === "hidden" ||
              a.closest("[hidden], [aria-hidden='true'], nav, footer, aside")) continue;
          const label = clean(a.innerText || a.getAttribute("aria-label") || a.title);
          const href = a.href || "";
          if (!label || !/^https?:\/\//i.test(href) || seenLinks.has(href)) continue;
          seenLinks.add(href);
          links.push({text: label.slice(0, 180), url: href.slice(0, 2000)});
          if (links.length >= 30) break;
        }

        return {
          title: (document.title || "").slice(0, 300),
          text: uniqueLines.join("\n").slice(0, 12000),
          headings,
          links
        };
    }""")

def sanitize_network_url(value: str) -> tuple[str, list[dict[str, str]]]:
    """Keep endpoint and query parameter names while redacting sensitive values."""
    try:
        parsed = urlsplit(value)
        query_items, safe_pairs = [], []
        for key, item_value in parse_qsl(parsed.query, keep_blank_values=True):
            safe_value = "[REDACTED]" if SENSITIVE_QUERY_KEY.search(key) else item_value[:200]
            query_items.append({"name": key[:120], "value": safe_value})
            safe_pairs.append((key, safe_value))
        safe_url = parsed._replace(netloc=parsed.hostname or "", query=urlencode(safe_pairs, doseq=True), fragment="").geturl()
        return safe_url[:2048], query_items[:40]
    except (TypeError, ValueError):
        return "<invalid-url>", []


def record_network_request(session: BrowserSession, request: Any) -> None:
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


async def record_network_response(session: BrowserSession, request: Any) -> None:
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
            event["redirectURL"] = str(headers.get("location", ""))[:2048]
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

def safe_log_url(value: str) -> str:
    """Keep query strings and fragments out of operational logs."""
    try:
        parsed = urlsplit(value)
        return f"{parsed.scheme}://{parsed.netloc}{parsed.path}"[:500]
    except Exception:
        return "<invalid-url>"


def require_key(value: str | None) -> None:
    if not API_KEY:
        raise HTTPException(status_code=503, detail="ADA_BROWSER_API_KEY não foi configurada.")
    if not value or not hmac.compare_digest(value, API_KEY):
        raise HTTPException(status_code=401, detail="Chave interna inválida.")


@asynccontextmanager
async def lifespan(_: FastAPI):
    global browser, playwright
    if not API_KEY:
        raise RuntimeError("ADA_BROWSER_API_KEY é obrigatória; não inicie o serviço sem autenticação.")
    playwright = await async_playwright().start()
    browser = await playwright.chromium.launch(headless=True, args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-background-networking", "--disable-extensions", "--disable-default-apps", "--disable-sync", "--disable-gpu"])
    try:
        yield
    finally:
        for item in list(sessions.values()):
            await item.context.close()
        sessions.clear()
        if browser:
            await browser.close()
        if playwright:
            await playwright.stop()


app = FastAPI(title="ADA-M Browser Service", version="1.0.0", lifespan=lifespan)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"ok": "true", "service": "ada-m-browser", "browser": "ready" if browser else "starting"}


@app.post("/v1/action")
async def browser_action(payload: BrowserAction, x_ada_browser_key: str | None = Header(default=None)) -> dict[str, Any]:
    require_key(x_ada_browser_key)
    request_id = uuid.uuid4().hex[:12]
    logger.info("browser_action_received request_id=%s action=%s", request_id, payload.action)
    if not SESSION_ID_RE.fullmatch(payload.session_id):
        raise HTTPException(status_code=400, detail="Identificador de sessão inválido.")
    allowed = {"open", "inspect", "click", "fill", "select", "press", "text", "screenshot", "tabs", "new_tab", "close_tab", "back", "forward", "refresh", "close", "hover", "scroll", "network_start", "network_stop", "network_status"}
    if payload.action not in allowed:
        raise HTTPException(status_code=400, detail="Ação de navegador não permitida.")

    session_was_created = False
    session = sessions.get(payload.session_id)
    # Deixe a expiração e remoção sob o bloqueio global de create_session;
    # se a sessão estiver ocupada, aguarde a ação atual em vez de fechá-la.
    if session and time.monotonic() - session.last_used > SESSION_TTL and not session.lock.locked():
        session = None
    if payload.action == "close":
        async with sessions_lock:
            closing_session = sessions.get(payload.session_id)
            if closing_session:
                async with closing_session.lock:
                    if sessions.get(payload.session_id) is closing_session:
                        sessions.pop(payload.session_id, None)
                        await closing_session.context.close()
        return {"ok": True, "closed": True}
    if session is None:
        session = await create_session(payload.session_id)
        session_was_created = True

    async with session.lock:
        session.last_used = time.monotonic()
        if payload.tab is not None:
            if payload.tab >= len(session.pages):
                raise HTTPException(status_code=404, detail="A aba solicitada não existe.")
            session.active_page = payload.tab
        page = session.pages[session.active_page]
        try:
            if payload.action == "network_start":
                session.network_events.clear()
                session.network_request_index.clear()
                session.network_capture_enabled = True
                return {"ok": True, "capturing": True, "max_events": MAX_NETWORK_EVENTS, "redaction": "headers, cookies and bodies are never captured; sensitive query values are redacted"}
            if payload.action == "network_status":
                return {"ok": True, "capturing": session.network_capture_enabled, "events": len(session.network_events), "max_events": MAX_NETWORK_EVENTS}
            if payload.action == "network_stop":
                session.network_capture_enabled = False
                await page.wait_for_timeout(100)
                har = build_network_har(session.network_events)
                endpoints = list(dict.fromkeys(f"{entry['request']['method']} {entry['request']['url']}" for entry in har["log"]["entries"]))
                return {"ok": True, "capturing": False, "events": len(har["log"]["entries"]), "endpoints": endpoints[:80], "har": har}
            if payload.action == "open":
                if not payload.url or not await is_public_url(payload.url):
                    raise HTTPException(status_code=400, detail="Informe uma URL HTTP(S) pública válida.")
                logger.info("browser_open_start request_id=%s url=%s", request_id, safe_log_url(payload.url))
                response = await page.goto(payload.url, wait_until="domcontentloaded", timeout=ACTION_TIMEOUT_MS)
                try:
                    await page.wait_for_load_state("networkidle", timeout=2500)
                except Exception:
                    pass
                await page.wait_for_timeout(450)
                content_type = response.headers.get("content-type", "") if response else ""
                readable = is_readable_content_type(content_type)
                extracted = await extract_page_content(page) if readable else {"title": (await page.title())[:300], "text": "", "headings": [], "links": []}
                logger.info("browser_open_complete request_id=%s status=%s final_url=%s title=%r", request_id, response.status if response else None, safe_log_url(page.url), extracted["title"][:160])
                result = {
                    "ok": True,
                    "url": page.url,
                    "title": extracted["title"],
                    "status": response.status if response else None,
                    "content_type": content_type.split(";", 1)[0][:120],
                    "text": extracted["text"][:MAX_TEXT_CHARS],
                    "headings": extracted["headings"],
                    "links": extracted["links"],
                }
                if not readable:
                    result["note"] = "A resposta não é uma página textual legível; nenhum conteúdo binário foi enviado ao agente."
                return result
            if payload.action == "inspect":
                elements = await page.locator("a:visible,button:visible,input:visible,textarea:visible,select:visible,[role=button]:visible,[role=link]:visible").evaluate_all("""els => els.filter(el => el.getClientRects().length).slice(0, 80).map((el, index) => ({index, tag: el.tagName.toLowerCase(), text: (el.innerText || el.value || el.getAttribute("aria-label") || "").trim().replace(/\\s+/g, " ").slice(0, 180), role: el.getAttribute("role") || "", aria_label: el.getAttribute("aria-label") || "", href: el.getAttribute("href") || "", type: el.getAttribute("type") || "", name: el.getAttribute("name") || "", placeholder: el.getAttribute("placeholder") || ""}))""")
                logger.info("browser_inspect_complete request_id=%s url=%s visible_elements=%d", request_id, safe_log_url(page.url), len(elements))
                return {"ok": True, "url": page.url, "title": (await page.title())[:300], "elements": elements}
            if payload.action == "hover":
                if not payload.selector and payload.index is None:
                    raise HTTPException(status_code=400, detail="A ação hover exige selector ou index obtido em inspect.")
                target = page.locator(payload.selector).first if payload.selector else page.locator("a:visible,button:visible,input:visible,textarea:visible,select:visible,[role=button]:visible,[role=link]:visible").nth(payload.index)
                await target.hover()
                await page.wait_for_timeout(150)
                extracted = await extract_page_content(page)
                return {"ok": True, "url": page.url, **extracted}
            if payload.action == "scroll":
                scroll_y_before = await page.evaluate("() => window.scrollY")
                await page.mouse.wheel(0, payload.delta_y)
                await page.wait_for_timeout(350)
                scroll_y_after = await page.evaluate("() => window.scrollY")
                visible_text = await page.evaluate("""() => {
                    const width = window.innerWidth;
                    const height = window.innerHeight;
                    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                    const lines = [];
                    const seen = new Set();
                    let node;
                    while ((node = walker.nextNode()) && lines.length < 60) {
                        const value = (node.nodeValue || "").replace(/\\s+/g, " ").trim();
                        if (value.length < 2 || seen.has(value)) continue;
                        const parent = node.parentElement;
                        if (!parent) continue;
                        const style = window.getComputedStyle(parent);
                        if (style.display === "none" || style.visibility === "hidden" || style.opacity === "0") continue;
                        const range = document.createRange();
                        range.selectNode(node);
                        const rects = [...range.getClientRects()];
                        if (!rects.some(rect => rect.width > 0 && rect.height > 0 && rect.bottom > 0 && rect.top < height && rect.right > 0 && rect.left < width)) continue;
                        seen.add(value);
                        lines.push(value.slice(0, 240));
                    }
                    return lines.join("\\n").slice(0, 5000);
                }""")
                return {
                    "ok": True,
                    "action": "scroll",
                    "url": page.url,
                    "title": (await page.title())[:300],
                    **build_scroll_evidence(payload.delta_y, scroll_y_before, scroll_y_after, visible_text),
                }
            if payload.action == "click":
                if not payload.selector and payload.index is None:
                    raise HTTPException(status_code=400, detail="A ação click exige selector ou index obtido em inspect.")
                target = page.locator(payload.selector).first if payload.selector else page.locator("a:visible,button:visible,input:visible,textarea:visible,select:visible,[role=button]:visible,[role=link]:visible").nth(payload.index)
                target_count = await target.count()
                target_info = await target.first.evaluate("""el => ({tag: el.tagName.toLowerCase(), role: el.getAttribute("role") || "", text: (el.innerText || el.value || el.getAttribute("aria-label") || "").trim().replace(/\\s+/g, " ").slice(0, 120)})""") if target_count else None
                logger.info("browser_click_start request_id=%s selector=%r index=%s matches=%d target=%s", request_id, (payload.selector or "")[:240], payload.index, target_count, target_info)
                await target.click()
                logger.info("browser_click_dispatched request_id=%s playwright=success", request_id)
                await page.wait_for_timeout(250)
                extracted = await extract_page_content(page)
                logger.info("browser_click_complete request_id=%s final_url=%s title=%r extracted_chars=%d", request_id, safe_log_url(page.url), extracted["title"][:160], len(extracted["text"]))
                return {"ok": True, "url": page.url, **extracted}
            if payload.action == "fill":
                if not payload.selector and payload.index is None:
                    raise HTTPException(status_code=400, detail="A ação fill exige selector ou index.")
                target = page.locator(payload.selector).first if payload.selector else page.locator("a:visible,button:visible,input:visible,textarea:visible,select:visible,[role=button]:visible,[role=link]:visible").nth(payload.index)
                await target.fill(payload.text or "")
                return {"ok": True, "filled": True, "selector": payload.selector}
            if payload.action == "select":
                if (not payload.selector and payload.index is None) or payload.value is None:
                    raise HTTPException(status_code=400, detail="A ação select exige selector ou index e value.")
                target = page.locator(payload.selector).first if payload.selector else page.locator("a:visible,button:visible,input:visible,textarea:visible,select:visible,[role=button]:visible,[role=link]:visible").nth(payload.index)
                selected = await target.select_option(value=payload.value)
                return {"ok": True, "selected": selected}
            if payload.action == "press":
                if (not payload.selector and payload.index is None) or not payload.key:
                    raise HTTPException(status_code=400, detail="A ação press exige selector ou index e key.")
                target = page.locator(payload.selector).first if payload.selector else page.locator("a:visible,button:visible,input:visible,textarea:visible,select:visible,[role=button]:visible,[role=link]:visible").nth(payload.index)
                await target.press(payload.key)
                return {"ok": True, "pressed": payload.key}
            if payload.action == "text":
                extracted = await extract_page_content(page)
                return {"ok": True, "url": page.url, **extracted}
            if payload.action == "screenshot":
                image = await page.screenshot(type="png", full_page=payload.full_page, animations="disabled")
                if len(image) > 5 * 1024 * 1024:
                    raise HTTPException(status_code=413, detail="Screenshot excede o limite de 5 MB; tente sem full_page.")
                return {"ok": True, "url": page.url, "image_base64": base64.b64encode(image).decode("ascii"), "mime_type": "image/png"}
            if payload.action == "tabs":
                return {"ok": True, "active": session.active_page, "tabs": [{"index": i, "url": p.url, "title": (await p.title())[:200]} for i, p in enumerate(session.pages)]}
            if payload.action == "new_tab":
                # "Abra o navegador" means show a blank browser, not create an
                # additional tab. Reuse the current tab so the one-tab default
                # remains compatible with small deployments and never returns 429.
                if not session_was_created and page.url != "about:blank":
                    await page.goto("about:blank", wait_until="commit", timeout=ACTION_TIMEOUT_MS)
                return {"ok": True, "tab": session.active_page, "tabs": len(session.pages), "url": page.url}
            if payload.action == "close_tab":
                if len(session.pages) <= 1:
                    raise HTTPException(status_code=400, detail="A última aba não pode ser fechada; use close para encerrar a sessão.")
                await page.close()
                session.pages.pop(session.active_page)
                session.active_page = min(session.active_page, len(session.pages) - 1)
                return {"ok": True, "active": session.active_page, "tabs": len(session.pages)}
            if payload.action == "back":
                await page.go_back(wait_until="domcontentloaded", timeout=ACTION_TIMEOUT_MS)
            elif payload.action == "forward":
                await page.go_forward(wait_until="domcontentloaded", timeout=ACTION_TIMEOUT_MS)
            elif payload.action == "refresh":
                await page.reload(wait_until="domcontentloaded", timeout=ACTION_TIMEOUT_MS)
            extracted = await extract_page_content(page)
            return {"ok": True, "url": page.url, **extracted}
        except HTTPException as exc:
            logger.warning("browser_action_http_error request_id=%s action=%s status=%s detail=%r", request_id, payload.action, exc.status_code, str(exc.detail)[:200])
            raise
        except Exception as exc:
            logger.exception("browser_action_failed request_id=%s action=%s error_type=%s", request_id, payload.action, type(exc).__name__)
            raise HTTPException(status_code=502, detail=f"Falha na ação do navegador: {type(exc).__name__}: {str(exc)[:240]}") from exc
