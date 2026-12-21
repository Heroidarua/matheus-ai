from pathlib import Path
from importlib.util import module_from_spec, spec_from_file_location

import pytest

MODULE_PATH = Path(__file__).resolve().parents[1] / "browser-service" / "captcha_detection.py"
SPEC = spec_from_file_location("ada_captcha_detection", MODULE_PATH)
captcha_detection = module_from_spec(SPEC)
SPEC.loader.exec_module(captcha_detection)


class FakeFrame:
    def __init__(self, url: str):
        self.url = url


class FakePage:
    def __init__(self, dom, frames=()):
        self.dom = dom
        self.frames = list(frames)

    async def evaluate(self, _script):
        return self.dom


def test_provider_detection_for_supported_challenges():
    assert captcha_detection._provider_from("https://www.google.com/recaptcha/api2/anchor") == "recaptcha"
    assert captcha_detection._provider_from("https://js.hcaptcha.com/1/api.js") == "hcaptcha"
    assert captcha_detection._provider_from("cf-turnstile") == "cloudflare_turnstile"
    assert captcha_detection._provider_from("https://client-api.arkoselabs.com") == "arkose"
    assert captcha_detection._provider_from("px-captcha") == "perimeterx"
    assert captcha_detection._provider_from("captcha-delivery.com") == "datadome"


@pytest.mark.asyncio
async def test_no_challenge_allows_navigation_to_continue():
    page = FakePage({"title": "Página normal", "hits": [], "text_hits": []})
    result = await captcha_detection.detect_captcha(page)
    assert result["detected"] is False
    assert result["recommended_action"] == "continue"
    assert result["human_action_required"] is False


@pytest.mark.asyncio
async def test_visible_challenge_pauses_for_human():
    page = FakePage({
        "title": "Verificação",
        "hits": [{"selector": ".cf-turnstile", "src": "", "class_name": "cf-turnstile", "id": ""}],
        "text_hits": [],
    })
    result = await captcha_detection.detect_captcha(page)
    assert result["detected"] is True
    assert result["provider"] == "cloudflare_turnstile"
    assert result["recommended_action"] == "pause_for_human_verification"
    assert result["human_action_required"] is True


@pytest.mark.asyncio
async def test_challenge_detected_from_iframe_url():
    page = FakePage(
        {"title": "Login", "hits": [], "text_hits": []},
        frames=[FakeFrame("https://newassets.hcaptcha.com/captcha/v1/iframe")],
    )
    result = await captcha_detection.detect_captcha(page)
    assert result["detected"] is True
    assert result["provider"] == "hcaptcha"
    assert result["evidence"][0]["source"] == "iframe"


def test_detected_captcha_marks_browser_action_as_paused():
    metadata = captcha_detection.captcha_action_metadata({"detected": True, "provider": "hcaptcha"})
    assert metadata == {
        "automation_paused": True,
        "next_step": "request_human_verification",
    }


def test_clear_page_does_not_pause_browser_action():
    metadata = captcha_detection.captcha_action_metadata({"detected": False, "provider": None})
    assert metadata == {"automation_paused": False}
