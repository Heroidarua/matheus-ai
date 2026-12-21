from __future__ import annotations

import pytest

from app.agent_runner import AgentTurnResult
from app.agent_runtime_loop import AgentRuntimeLoopContext, run_agent_runtime_loop


@pytest.mark.asyncio
async def test_runtime_loop_executes_tool_then_returns_final_answer():
    turns = [
        AgentTurnResult(data={"choices": []}, content='{"tool":"web_search","args":{"query":"x"}}', tool_call=("web_search", {"query": "x"})),
        AgentTurnResult(data={"choices": []}, content="Concluído", tool_call=None),
    ]
    executed = []
    statuses = []

    async def request_turn(messages, use_tools):
        return turns.pop(0)

    async def stop():
        return False

    async def resolve_no_tool(result):
        return False, result.content, result.data

    async def execute_tool(name, args, content):
        executed.append((name, args, content))
        return True, "", {}

    ctx = AgentRuntimeLoopContext(
        task="pesquise algo",
        messages=[],
        request_turn=request_turn,
        parse_tool_call=lambda text: None,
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
    assert executed == [("web_search", {"query": "x"}, turns[0].content)]
    assert statuses == ["Pesquisando…", "Processando…"]


@pytest.mark.asyncio
async def test_runtime_loop_disables_tools_for_file_content_fallback():
    use_tools_values = []

    async def request_turn(messages, use_tools):
        use_tools_values.append(use_tools)
        return AgentTurnResult(data={}, content="conteúdo", tool_call=None)

    async def stop():
        return False

    async def resolve_no_tool(result):
        return False, result.content, result.data

    async def execute_tool(name, args, content):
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
