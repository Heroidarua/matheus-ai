import pytest

from app.agent_no_tool_call import AgentNoToolCallContext, resolve_agent_no_tool_call


def make_context(**overrides):
    state = {
        "browser_recovery_attempts": 0,
        "document_content_attempts": 0,
        "file_content_fallback_attempts": 0,
        "malformed_tool_retries": 0,
        "step_count": 0,
        "pause_reason": None,
    }
    calls = {"persisted": [], "created": [], "published": [], "progress": []}
    async def persist(status):
        calls["persisted"].append(status)
    def create(owner, name, body):
        item = {"id": "file-1", "file_name": name, "owner": owner, "body": body}
        calls["created"].append(item)
        return item
    args = dict(
        task="criar arquivo saida.txt",
        content="x" * 200,
        data={},
        messages=[],
        state=state,
        required_browser_steps=[],
        completed_browser_steps=set(),
        generated_files=[],
        events=[],
        session_id="owner-1",
        job_id="job-1",
        document_download_requested=False,
        terminal_required=False,
        terminal_calls_this_run=0,
        recovery_max_attempts=2,
        persist_job=persist,
        create_generated_file=create,
        publish_generated_file=lambda item: calls["published"].append(item),
        publish_progress=lambda item: calls["progress"].append(item),
        extract_document_content=lambda text: text,
        is_substantive_document_content=lambda text: len(text) >= 100,
        is_file_creation_request=lambda task: "arquivo" in task,
        is_document_download_request=lambda task: "pdf" in task,
        looks_like_tool_call=lambda text: text.lstrip().startswith("{"),
        set_pause_reason=lambda value: state.__setitem__("pause_reason", value),
        set_step_count=lambda value: state.__setitem__("step_count", value),
    )
    args.update(overrides)
    return AgentNoToolCallContext(**args), calls


@pytest.mark.asyncio
async def test_browser_step_not_confirmed_requests_recovery():
    ctx, calls = make_context(
        required_browser_steps=["open"],
        content="Não consegui abrir."
    )
    result = await resolve_agent_no_tool_call(ctx)
    assert result.continue_loop is True
    assert ctx.state["browser_recovery_attempts"] == 1
    assert "browser action='open'" in ctx.messages[-1]["content"]
    assert calls["persisted"] == ["running"]


@pytest.mark.asyncio
async def test_plain_text_file_fallback_creates_and_confirms_file():
    ctx, calls = make_context(content="Conteúdo válido " * 20)
    result = await resolve_agent_no_tool_call(ctx)
    assert result.continue_loop is False
    assert "criado com sucesso" in result.reply
    assert calls["created"][0]["file_name"] == "saida.txt"
    assert len(calls["published"]) == 1
    assert result.data["generated_files"] == calls["published"]
    assert calls["persisted"] == ["completed"]


@pytest.mark.asyncio
async def test_malformed_file_call_first_requests_plain_content():
    ctx, calls = make_context(content='{"tool": "create_file"')
    result = await resolve_agent_no_tool_call(ctx)
    assert result.continue_loop is True
    assert ctx.state["file_content_fallback_attempts"] == 1
    assert "NÃO emita JSON" in ctx.messages[-1]["content"]
    assert calls["persisted"] == ["running"]


@pytest.mark.asyncio
async def test_normal_text_finalizes_job():
    ctx, calls = make_context(
        task="explique um conceito",
        content="Resposta final.",
        is_file_creation_request=lambda _task: False,
        is_document_download_request=lambda _task: False,
    )
    result = await resolve_agent_no_tool_call(ctx)
    assert result.continue_loop is False
    assert result.reply == "Resposta final."
    assert ctx.messages[-1] == {"role": "assistant", "content": "Resposta final."}
    assert calls["persisted"] == ["completed"]


@pytest.mark.asyncio
async def test_document_download_saves_pdf_after_substantive_content():
    ctx, calls = make_context(
        task="gerar um PDF",
        content="Conteúdo do documento " * 20,
        document_download_requested=True,
        is_file_creation_request=lambda _task: False,
        is_document_download_request=lambda _task: True,
    )
    result = await resolve_agent_no_tool_call(ctx)
    assert result.continue_loop is False
    assert calls["created"][0]["file_name"] == "documento-ada-m.pdf"
    assert "PDF criado com sucesso" in result.reply


@pytest.mark.asyncio
async def test_malformed_tool_exhaustion_sets_pause_reason_before_checkpoint():
    ctx, calls = make_context(
        content='{"tool": "browser"',
        state={
            "browser_recovery_attempts": 0,
            "document_content_attempts": 0,
            "file_content_fallback_attempts": 1,
            "malformed_tool_retries": 2,
            "step_count": 0,
            "pause_reason": None,
        },
        task="executar browser",
        is_file_creation_request=lambda _task: False,
        is_document_download_request=lambda _task: False,
    )
    result = await resolve_agent_no_tool_call(ctx)
    assert result.continue_loop is False
    assert ctx.state["pause_reason"] == "Chamada de ferramenta inválida; checkpoint preservado."
    assert calls["persisted"] == ["paused"]


@pytest.mark.asyncio
async def test_generated_file_updates_step_count_before_completion_checkpoint():
    ctx, calls = make_context(content="Conteúdo válido " * 20)
    result = await resolve_agent_no_tool_call(ctx)
    assert result.continue_loop is False
    assert ctx.state["step_count"] == 1
    assert calls["persisted"] == ["completed"]


@pytest.mark.asyncio
async def test_uncertain_file_storage_result_pauses_with_pending_intent():
    def fail_create(_owner, _name, _body):
        raise RuntimeError("database connection lost after write")

    ctx, calls = make_context(
        content="Conteúdo válido " * 20,
        create_generated_file=fail_create,
    )
    result = await resolve_agent_no_tool_call(ctx)

    assert result.continue_loop is False
    assert "pode ter sido salvo" in result.reply
    assert ctx.state["pending_tool"]["name"] == "create_file"
    assert ctx.state["pause_reason"]
    assert calls["persisted"] == ["paused"]
