from types import SimpleNamespace

import pytest

from app.agent_tool_handlers import build_agent_tool_handlers


@pytest.mark.asyncio
async def test_calculator_handler_is_sync_and_updates_status():
    context = SimpleNamespace(
        loop_status={},
        calcular_seguro=lambda expression: "42",
    )
    handlers = build_agent_tool_handlers(context)

    result = handlers["calculate"](expression="6 * 7")

    assert result == {"ok": True, "result": "42"}
    assert context.loop_status["status"] == "Calculando…"


@pytest.mark.asyncio
async def test_web_search_handler_merges_sources_without_duplicate_urls():
    context = SimpleNamespace(
        loop_status={},
        sources=[{"url": "https://example.com", "title": "Existing"}],
        tool_web_search=lambda query, limit: _search_result(query, limit),
    )
    handlers = build_agent_tool_handlers(context)

    result = await handlers["web_search"](query="ADA-M", limit=3)

    assert result["ok"] is True
    assert [item["url"] for item in context.sources] == [
        "https://example.com",
        "https://example.org",
    ]
    assert context.loop_status["status"] == "Pesquisando…"


async def _search_result(query, limit):
    return {
        "ok": True,
        "query": query,
        "limit": limit,
        "results": [
            {"url": "https://example.com", "title": "Duplicate"},
            {"url": "https://example.org", "title": "New"},
        ],
    }


@pytest.mark.asyncio
async def test_spiderfoot_handler_requires_explicit_authorization():
    context = SimpleNamespace(
        job_task="Investigue este domínio",
        extract_spiderfoot_target=lambda task: "example.com",
        is_authorized_spiderfoot_request=lambda task: False,
        loop_status={},
        run_spiderfoot_scan=lambda target: pytest.fail("must not run"),
        events=[],
        get_step_count=lambda: 1,
    )
    handlers = build_agent_tool_handlers(context)

    result = await handlers["spiderfoot_scan"](target="example.com")

    assert result["ok"] is False
    assert "autorização explícita" in result["error"]


@pytest.mark.asyncio
async def test_browser_handler_forwards_arguments_and_records_confirmed_step():
    calls = []

    async def browser(session_id, action, **kwargs):
        calls.append((session_id, action, kwargs))
        return {"ok": True, "url": "https://example.com"}

    context = SimpleNamespace(
        loop_status={},
        tool_browser_action=browser,
        browser_session_id="browser-session",
        required_browser_steps={"open"},
        completed_browser_steps=set(),
        tool_web_fetch=lambda url: pytest.fail("fallback not expected"),
    )
    handlers = build_agent_tool_handlers(context)

    result = await handlers["browser"](
        action="open", url="https://example.com", wait_until="domcontentloaded"
    )

    assert result["ok"] is True
    assert calls == [(
        "browser-session",
        "open",
        {"url": "https://example.com", "wait_until": "domcontentloaded"},
    )]
    assert context.completed_browser_steps == {"open"}


@pytest.mark.asyncio
async def test_image_handler_uses_injected_domain_error_not_fastapi_exception():
    class ImageGenerationError(Exception):
        status_code = 429
        detail = "Limite de geração atingido"

    async def generate_image(*args, **kwargs):
        raise ImageGenerationError("rate limited")

    context = SimpleNamespace(
        loop_status={},
        session_id="session-1",
        generate_image_for_agent=generate_image,
        emit_image=lambda *args: pytest.fail("image must not be emitted"),
        events=[],
        get_step_count=lambda: 2,
        image_error_type=ImageGenerationError,
    )
    handlers = build_agent_tool_handlers(context)

    result = await handlers["generate_image"](prompt="paisagem", style="realista")

    assert result == {"ok": False, "error": "Limite de geração atingido"}
    assert context.events[-1]["error"] == "429"


@pytest.mark.asyncio
async def test_terminal_handler_reads_live_call_counters():
    counters = {"run": 2, "total": 7}
    calls = []

    async def terminal(session, command, on_event):
        calls.append((session, command))
        return {"ok": True, "stdout": "ok", "stderr": "", "exit_code": 0}

    context = SimpleNamespace(
        job_task="execute authorized command",
        terminal_required=True,
        is_terminal_tool_call_authorized=lambda *args, **kwargs: True,
        get_terminal_calls_this_run=lambda: counters["run"],
        get_terminal_calls_total=lambda: counters["total"],
        loop_status={},
        emit_event=lambda event: None,
        get_step_count=lambda: 4,
        redact_terminal_preview=lambda value: str(value or ""),
        run_terminal_command=terminal,
        terminal_session="session-1",
        forward_terminal_event=lambda event: None,
    )
    handlers = build_agent_tool_handlers(context)

    result = await handlers["terminal"](command="printf ok")

    assert result["ok"] is True
    assert context.loop_status["status"] == "Executando comando de terminal 2…"
    counters.update(run=3, total=8)
    await handlers["terminal"](command="printf again")
    assert context.loop_status["status"] == "Executando comando de terminal 3…"
    assert calls == [("session-1", "printf ok"), ("session-1", "printf again")]
