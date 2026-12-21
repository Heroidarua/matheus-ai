"""Detecção conservadora de desafios CAPTCHA em páginas Playwright.

Não resolve nem contorna desafios. Apenas identifica sinais visíveis e orienta
a pausa para validação humana ou uso de um fluxo oficial de acessibilidade.
"""
from __future__ import annotations

from typing import Any

PROVIDER_PATTERNS = (
    ("recaptcha", ("google.com/recaptcha", "recaptcha/api", "g-recaptcha", "recaptcha")),
    ("hcaptcha", ("hcaptcha.com", "h-captcha", "hcaptcha")),
    ("cloudflare_turnstile", ("challenges.cloudflare.com/turnstile", "cf-turnstile", "turnstile")),
    ("arkose", ("arkoselabs.com", "funcaptcha", "arkose")),
    ("perimeterx", ("perimeterx", "px-captcha", "_pxcaptcha")),
    ("datadome", ("datadome", "captcha-delivery.com")),
)

DOM_SCAN = r"""() => {
  const visible = el => {
    if (!el || !el.getClientRects().length) return false;
    const s = getComputedStyle(el);
    return s.display !== "none" && s.visibility !== "hidden" && s.opacity !== "0";
  };
  const selectors = [
    ".g-recaptcha", "[data-sitekey]", ".h-captcha", "[data-hcaptcha-widget-id]",
    ".cf-turnstile", "iframe[src*='recaptcha']", "iframe[src*='hcaptcha']",
    "iframe[src*='challenges.cloudflare.com']", "iframe[src*='arkoselabs']",
    "iframe[src*='funcaptcha']", "iframe[src*='perimeterx']",
    "iframe[src*='captcha-delivery.com']", "#captcha", "[id*='captcha' i]",
    "[class*='captcha' i]", "[data-testid*='captcha' i]"
  ];
  const hits = [];
  for (const selector of selectors) {
    let nodes = [];
    try { nodes = [...document.querySelectorAll(selector)]; } catch (_) {}
    for (const el of nodes.slice(0, 8)) {
      if (!visible(el)) continue;
      hits.push({
        selector,
        tag: el.tagName.toLowerCase(),
        id: (el.id || "").slice(0, 100),
        class_name: (typeof el.className === "string" ? el.className : "").slice(0, 140),
        src: (el.getAttribute("src") || "").slice(0, 500),
        text: (el.innerText || el.getAttribute("aria-label") || "").trim().replace(/\s+/g, " ").slice(0, 180)
      });
      if (hits.length >= 20) break;
    }
    if (hits.length >= 20) break;
  }
  const bodyText = (document.body?.innerText || "").slice(0, 12000);
  const textPatterns = [
    ["challenge_text", /verify you are human|are you human|confirm you are not a robot|complete the security check|security verification|verifica[cç][aã]o de seguran[cç]a|confirme que voc[eê] n[aã]o [eé] um rob[oô]/i],
    ["cloudflare_text", /checking your browser|just a moment\.\.\.|attention required|ray id/i],
    ["captcha_text", /captcha|hcaptcha|recaptcha|turnstile/i]
  ];
  const textHits = textPatterns.filter(([, re]) => re.test(bodyText)).map(([name]) => name);
  return {title: (document.title || "").slice(0, 250), hits, text_hits: textHits};
}"""


def _provider_from(value: str) -> str | None:
    lowered = (value or "").lower()
    for provider, patterns in PROVIDER_PATTERNS:
        if any(pattern in lowered for pattern in patterns):
            return provider
    return None


async def detect_captcha(page: Any) -> dict[str, Any]:
    """Return provider, evidence and safe next step without interacting with challenge."""
    try:
        dom = await page.evaluate(DOM_SCAN)
    except Exception:
        dom = {"title": "", "hits": [], "text_hits": []}

    evidence: list[dict[str, str]] = []
    providers: list[str] = []
    for hit in dom.get("hits", []):
        combined = " ".join(str(hit.get(key, "")) for key in ("selector", "src", "class_name", "id"))
        provider = _provider_from(combined)
        if provider and provider not in providers:
            providers.append(provider)
        evidence.append({
            "source": "visible_dom",
            "indicator": str(hit.get("selector", "captcha_marker"))[:160],
            "provider": provider or "unknown",
        })

    for frame in getattr(page, "frames", []):
        frame_url = getattr(frame, "url", "") or ""
        provider = _provider_from(frame_url)
        if provider:
            if provider not in providers:
                providers.append(provider)
            evidence.append({
                "source": "iframe",
                "indicator": frame_url.split("?", 1)[0][:240],
                "provider": provider,
            })

    text_hits = dom.get("text_hits", [])
    for marker in text_hits:
        evidence.append({"source": "page_text", "indicator": marker, "provider": "unknown"})

    detected = bool(evidence)
    if not detected:
        confidence = "none"
    elif any(item["source"] in {"visible_dom", "iframe"} for item in evidence):
        confidence = "high"
    else:
        confidence = "medium"

    provider = providers[0] if len(providers) == 1 else ("multiple" if providers else ("unknown" if detected else None))
    return {
        "detected": detected,
        "provider": provider,
        "providers": providers,
        "confidence": confidence,
        "title": dom.get("title", ""),
        "evidence": evidence[:25],
        "human_action_required": detected,
        "recommended_action": (
            "pause_for_human_verification"
            if detected else "continue"
        ),
        "message": (
            "Foi identificado um possível CAPTCHA. A navegação deve pausar para validação humana "
            "ou usar a alternativa oficial de acessibilidade oferecida pelo site."
            if detected else "Nenhum sinal de CAPTCHA foi identificado."
        ),
    }


def captcha_action_metadata(captcha: dict[str, Any]) -> dict[str, Any]:
    """Return an explicit pause instruction for the browser-agent layer."""
    if captcha.get("detected"):
        return {
            "automation_paused": True,
            "next_step": "request_human_verification",
        }
    return {"automation_paused": False}
