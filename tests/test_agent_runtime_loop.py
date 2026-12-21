from __future__ import annotations

import pytest

from app.agent_runtime_loop import AgentRuntimeLoopContext, run_agent_runtime_loop


class FakeResponse:
    def __init__(self, data):
        self._data = data

    def raise_for_status(self):
        return None

    def json(self):
        return self._data


@pytest.mark.asyncio
async def test_runtime_loop_executes_tool_then_returns_final_answer():
    responses = [
        {"choices": [{"message": {"content": "tool call"}}]},
        {"choices": [{"message": {"content": "Concluído"}}]},
    ]
    executed = []
    statuses = []
    requested_tool_modes = []

    async def request_turn(messages, use_tools):
        requested_tool_modes.append(use_tools)
        return FakeResponse(responses.pop(0))

    async def stop():
        return False

    def parse_tool_call(content):
        return ("web_search", {"query": "x"}) if content == "tool call" else None

    async def resolve_no_tool(result):
        return False, result.content, result.data

    async def execute_tool(name, args, content, data):
        executed.append((name, args, content, data))
        return True, "", {}

    ctx = AgentRuntimeLoopContext(
        task="pesquise algo",
        messages=[],
        request_turn=request_turn,
        parse_tool_call=parse_tool_call,
        stop_requested=stop,
        resolve_no_tool_call=resolve_no_tool,
        execute_tool_call=execute_tool,
        is_file_creation_request=lambda _task: False,
        is_document_download_request=lambda _task: False,
        has_generated_files=lambda: False,
        has_file_content_fallback=lambda: False,
        set_status=statuses.append,
        model_name="test-model",
    )

    result = await run_agent_runtime_loop(ctx)

    assert result.reply == "Concluído"
    assert executed == [("web_search", {"query": "x"}, "tool call", {"choices": [{"message": {"content": "tool call"}}]})]
    assert statuses == ["Pesquisando…", "Processando…"]
    assert requested_tool_modes == [True, True]


@pytest.mark.asyncio
async def test_runtime_loop_disables_tools_for_file_content_fallback():
    use_tools_values = []

    async def request_turn(messages, use_tools):
        use_tools_values.append(use_tools)
        return FakeResponse({"choices": [{"message": {"content": "conteúdo"}}]})

    async def stop():
        return False

    async def resolve_no_tool(result):
        return False, result.content, result.data

    async def execute_tool(name, args, content, data):
        raise AssertionError("No tool should execute")

    ctx = AgentRuntimeLoopContext(
        task="crie arquivo.txt",
        messages=[],
        request_turn=request_turn,
        parse_tool_call=lambda text: None,
        stop_requested=stop,
        resolve_no_tool_call=resolve_no_tool,
        execute_tool_call=execute_tool,
        is_file_creation_request=lambda _task: True,
        is_document_download_request=lambda _task: False,
        has_generated_files=lambda: False,
        has_file_content_fallback=lambda: True,
        set_status=lambda _status: None,
    )

    result = await run_agent_runtime_loop(ctx)

    assert result.reply == "conteúdo"
    assert use_tools_values == [False]


@pytest.mark.asyncio
async def test_runtime_loop_stops_at_configured_turn_budget_without_extra_model_call():
    calls = []

    async def request_turn(messages, use_tools):
        calls.append((messages, use_tools))
        return FakeResponse({"choices": [{"message": {"content": "still working"}}]})

    async def stop():
        return False

    async def resolve_no_tool(result):
        return True, "", {}

    async def execute_tool(name, args, content, data):
        return True, "", {}

    ctx = AgentRuntimeLoopContext(
        task="continue",
        messages=[],
        request_turn=request_turn,
        parse_tool_call=lambda _text: ("web_search", {"query": "x"}),
        stop_requested=stop,
        resolve_no_tool_call=resolve_no_tool,
        execute_tool_call=execute_tool,
        is_file_creation_request=lambda _task: False,
        is_document_download_request=lambda _task: False,
        has_generated_files=lambda: False,
        has_file_content_fallback=lambda: False,
        set_status=lambda _status: None,
        model_name="test-model",
        max_turns=2,
    )

    result = await run_agent_runtime_loop(ctx)

    assert len(calls) == 2
    assert result.data["budget_exhausted"] is True
    assert "pausada" in result.reply
