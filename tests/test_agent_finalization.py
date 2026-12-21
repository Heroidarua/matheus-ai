import pytest

from app.agent_finalization import AgentFinalizationContext, finalize_agent_runtime_turn


class FakeResponse:
    def __init__(self, content):
        self.content = content
    def raise_for_status(self):
        return None
    def json(self):
        return {"choices": [{"message": {"content": self.content}}]}


@pytest.mark.asyncio
async def test_finalization_completes_job_and_preserves_generated_files():
    persisted = []
    messages = [{"role": "user", "content": "faça algo"}]
    files = [{"id": "file-1", "file_name": "saida.txt"}]
    async def request_model(_messages, use_tools):
        assert use_tools is False
        return FakeResponse("Concluído com base nas evidências.")
    async def persist(status):
        persisted.append(status)
    reply, data = await finalize_agent_runtime_turn(AgentFinalizationContext(
        messages=messages, request_model=request_model,
        parse_tool_call=lambda _content: None,
        required_browser_steps=[], events=[], pause_reason=None,
        budget_exhausted=False, job_id="job-1", persist_job=persist,
        generated_files=files,
    ))
    assert reply == "Concluído com base nas evidências."
    assert data["generated_files"] == files
    assert persisted == ["completed"]
    assert messages[-1] == {"role": "assistant", "content": reply}


@pytest.mark.asyncio
async def test_finalization_adds_confirmed_browser_evidence_only():
    async def request_model(_messages, _use_tools):
        return FakeResponse("A navegação foi realizada.")
    async def persist(_status):
        raise AssertionError("job without id must not be persisted")
    events = [
        {"tool": "browser", "action": "open", "ok": True,
         "browser_evidence": {"title": "Exemplo", "url": "https://example.com"}},
        {"tool": "browser", "action": "inspect", "ok": False},
    ]
    reply, _data = await finalize_agent_runtime_turn(AgentFinalizationContext(
        messages=[], request_model=request_model,
        parse_tool_call=lambda _content: None,
        required_browser_steps=["open", "inspect"], events=events,
        pause_reason=None, budget_exhausted=False, job_id=None,
        persist_job=persist, generated_files=[],
    ))
    assert "- open: página aberta; título: Exemplo; URL: https://example.com." in reply
    assert "- inspect: não confirmado pelo serviço Chromium." in reply


@pytest.mark.asyncio
async def test_paused_finalization_persists_checkpoint_and_explains_resume():
    persisted = []
    async def request_model(_messages, _use_tools):
        return FakeResponse("Somente etapas confirmadas.")
    async def persist(status):
        persisted.append(status)
    reply, _data = await finalize_agent_runtime_turn(AgentFinalizationContext(
        messages=[], request_model=request_model,
        parse_tool_call=lambda _content: None,
        required_browser_steps=[], events=[], pause_reason="Limite atingido.",
        budget_exhausted=True, job_id="job-2", persist_job=persist,
        generated_files=[],
    ))
    assert persisted == ["budget_exhausted", "budget_exhausted"]
    assert "Tarefa pausada com checkpoint salvo" in reply
    assert "Limite atingido." in reply
