import pytest

from app.agent_tool_loop import AgentToolCallContext, execute_agent_tool_call


class FakeExecutor:
    def __init__(self, result):
        self.result = result
        self.calls = []

    async def execute(self, name, args):
        self.calls.append((name, args))
        return self.result


def make_context(result, *, task="pesquise algo", cancelled=False, shutting_down=False):
    events, messages, persisted, progress, logs = [], [], [], [], []
    state = {
        "pending_tool": None, "step_count": 2,
        "terminal_calls_total": 3, "terminal_calls_this_run": 0,
        "generated_files": [], "pause_reason": "",
    }
    data = {"model": "test-model"}
    async def persist(status):
        persisted.append(status)
    async def stop():
        return cancelled or shutting_down
    async def cancel():
        return cancelled
    async def shutdown():
        return shutting_down
    ctx = AgentToolCallContext(
        task=task, model_name="test-model", messages=messages, events=events,
        state=state, data=data, executor=FakeExecutor(result),
        persist_job=persist, stop_if_cancelled=stop,
        cancellation_requested=cancel,
        shutdown_requested=shutdown,
        publish_progress=progress.append,
        is_file_creation_request=lambda value: "arquivo" in value,
        is_document_download_request=lambda value: "pdf" in value,
        log=logs.append,
    )
    return ctx, events, messages, persisted, progress, logs


@pytest.mark.asyncio
async def test_tool_execution_persists_intent_and_result():
    ctx, events, messages, persisted, progress, logs = make_context({"ok": True, "value": 42})
    result = await execute_agent_tool_call(ctx, "calculate", {"expression": "6*7"}, '{"tool":"calculate"}')
    assert result is None
    assert ctx.state["step_count"] == 3
    assert ctx.state["pending_tool"] is None
    assert persisted == ["running", "running"]
    assert messages[0]["role"] == "assistant"
    assert "Resultado da ferramenta" in messages[1]["content"]
    assert events[0]["tool"] == "calculate"
    assert progress[0]["ok"] is True
    assert logs


@pytest.mark.asyncio
async def test_terminal_call_counters_increment_before_execution():
    ctx, _events, _messages, _persisted, _progress, _logs = make_context({"ok": True})
    await execute_agent_tool_call(ctx, "terminal", {"command": "pwd"}, '{"tool":"terminal"}')
    assert ctx.state["terminal_calls_total"] == 4
    assert ctx.state["terminal_calls_this_run"] == 1


@pytest.mark.asyncio
async def test_cancel_before_tool_execution_does_not_call_executor():
    ctx, _events, _messages, persisted, _progress, _logs = make_context({"ok": True}, cancelled=True)
    result = await execute_agent_tool_call(ctx, "terminal", {"command": "pwd"}, "{}")
    assert result is not None and result.data["cancelled"] is True
    assert ctx.executor.calls == []
    assert persisted == ["running", "cancelled"]


@pytest.mark.asyncio
async def test_shutdown_before_tool_execution_pauses_without_calling_executor():
    ctx, _events, _messages, persisted, _progress, _logs = make_context(
        {"ok": True}, shutting_down=True,
    )
    result = await execute_agent_tool_call(
        ctx, "terminal", {"command": "pwd"}, "{}"
    )
    assert result is not None
    assert result.data["shutdown"] is True
    assert ctx.executor.calls == []
    assert ctx.state["pending_tool"] is None
    assert "manutenção" in ctx.state["pause_reason"].lower()
    assert persisted == ["running", "paused"]


@pytest.mark.asyncio
async def test_uncertain_tool_outcome_pauses_and_preserves_pending_intent():
    ctx, _events, _messages, persisted, progress, _logs = make_context(
        {"ok": False, "uncertain": True, "error": "connection lost"},
    )
    result = await execute_agent_tool_call(
        ctx, "terminal", {"command": "deploy"}, '{"tool":"terminal"}'
    )
    assert result is not None
    assert result.data["tool_outcome_uncertain"] is True
    assert ctx.state["pending_tool"] == {
        "name": "terminal", "args": {"command": "deploy"}
    }
    assert persisted == ["running", "paused"]
    assert "incerto" in ctx.state["pause_reason"].lower()
    assert progress[-1]["uncertain"] is True


@pytest.mark.asyncio
async def test_confirmed_file_creation_completes_task():
    ctx, events, messages, persisted, progress, _logs = make_context(
        {"ok": True, "file": {"file_name": "saida.txt"}},
        task="crie um arquivo",
    )
    result = await execute_agent_tool_call(ctx, "create_file", {"name": "saida.txt"}, '{"tool":"create_file"}')
    assert result is not None
    assert "saida.txt" in result.reply
    assert persisted == ["running", "completed"]
    assert ctx.state["pending_tool"] is None
    assert messages[-1]["role"] == "assistant"
    assert events[0]["tool"] == "create_file"
    assert progress[-1]["status"] == "Arquivo salvo; tarefa concluída."


@pytest.mark.asyncio
async def test_failed_file_creation_does_not_claim_completion():
    ctx, _events, _messages, persisted, _progress, _logs = make_context(
        {"ok": False, "error": "storage down"},
        task="crie um arquivo",
    )
    result = await execute_agent_tool_call(ctx, "create_file", {"name": "saida.txt"}, "{}")
    assert result is None
    assert persisted == ["running", "running"]


@pytest.mark.asyncio
async def test_side_effecting_tool_exception_is_paused_as_uncertain():
    ctx, _events, _messages, persisted, _progress, _logs = make_context({"ok": True})

    class RaisingExecutor:
        async def execute(self, _name, _args):
            raise TimeoutError("transport disappeared")

    ctx.executor = RaisingExecutor()
    result = await execute_agent_tool_call(
        ctx, "terminal", {"command": "restart service"}, '{"tool":"terminal"}'
    )
    assert result is not None
    assert result.data["tool_outcome_uncertain"] is True
    assert ctx.state["pending_tool"]["name"] == "terminal"
    assert persisted == ["running", "paused"]
