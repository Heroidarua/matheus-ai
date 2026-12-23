from __future__ import annotations

import pytest

from app.agent_job_runner import build_agent_job_runner


@pytest.mark.asyncio
async def test_background_runner_pauses_uncertain_tool_without_replaying_it():
    runner = build_agent_job_runner()
    checkpoint_calls = []

    async def checkpoint(state):
        checkpoint_calls.append(state)

    async def cancellation_requested():
        return False

    async def shutdown_requested():
        return False

    result = await runner(
        {
            "id": "job-uncertain",
            "owner_id": "owner-uncertain",
            "task": "Execute uma ação",
            "state": {
                "pending_tool": {"name": "terminal", "args": {"command": "echo unsafe-to-repeat"}},
                "messages": [{"role": "user", "content": "Execute uma ação"}],
            },
        },
        checkpoint,
        cancellation_requested,
        shutdown_requested,
    )

    assert result.status == "paused"
    assert result.state["pending_tool"]["name"] == "terminal"
    assert checkpoint_calls == []


@pytest.mark.asyncio
async def test_background_runner_rejects_job_without_stable_owner_or_id():
    runner = build_agent_job_runner()

    async def unused(*_args):
        raise AssertionError("callbacks must not be invoked")

    with pytest.raises(ValueError, match="owner_id"):
        await runner(
            {"id": "job-invalid", "owner_id": "", "task": "Task", "state": {}},
            unused,
            unused,
            unused,
        )


class FakeModelResponse:
    status_code = 200

    def __init__(self, content):
        self.content = content

    def raise_for_status(self):
        return None

    def json(self):
        return {"choices": [{"message": {"content": self.content}}]}


def install_fake_model_client(monkeypatch, responses):
    import app.agent_job_runner as runner_module

    class FakeModelClient:
        def __init__(self, **_kwargs):
            pass

        async def complete(self, _client, _messages, _use_tools):
            return FakeModelResponse(responses.pop(0))

    monkeypatch.setattr(runner_module, "AgentModelClient", FakeModelClient)


@pytest.mark.asyncio
async def test_background_runner_executes_a_full_model_turn_without_request(monkeypatch):
    from app import main

    install_fake_model_client(monkeypatch, ["Resposta final confirmada."])
    monkeypatch.setattr(main, "USE_ANTHROPIC", False)
    monkeypatch.setattr(main, "INFERX_BASE_URL", "")
    monkeypatch.setattr(main, "INFERX_MODEL", "")
    monkeypatch.setattr(main, "INFERX_API_KEY", "")
    monkeypatch.setattr(main, "MODEL_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setattr(main, "MODEL_NAME", "gemma4:31b")
    monkeypatch.setattr(main, "OPENAI_API_KEY", "test-key")

    runner = build_agent_job_runner()
    checkpoints = []

    async def checkpoint(state):
        checkpoints.append(state)

    async def no():
        return False

    result = await runner(
        {
            "id": "job-simple",
            "owner_id": "owner-simple",
            "task": "Responda olá",
            "state": {
                "messages": [
                    {"role": "system", "content": "Responda em português."},
                    {"role": "user", "content": "Responda olá"},
                ],
                "conversation_id": "conversation-123",
            },
        },
        checkpoint,
        no,
        no,
    )

    assert result.status == "completed"
    assert result.state["reply"] == "Resposta final confirmada."
    assert checkpoints == []


@pytest.mark.asyncio
async def test_background_runner_executes_tool_and_checkpoints_without_http_request(monkeypatch):
    from app import main

    install_fake_model_client(
        monkeypatch,
        [
            '{"tool":"calculate","args":{"expression":"1+1"}}',
            "O cálculo foi confirmado: 2.",
        ],
    )
    monkeypatch.setattr(main, "USE_ANTHROPIC", False)
    monkeypatch.setattr(main, "INFERX_BASE_URL", "")
    monkeypatch.setattr(main, "INFERX_MODEL", "")
    monkeypatch.setattr(main, "INFERX_API_KEY", "")
    monkeypatch.setattr(main, "MODEL_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setattr(main, "MODEL_NAME", "gemma4:31b")
    monkeypatch.setattr(main, "OPENAI_API_KEY", "test-key")

    runner = build_agent_job_runner()
    checkpoints = []

    async def checkpoint(state):
        checkpoints.append(dict(state))

    async def no():
        return False

    result = await runner(
        {
            "id": "job-calculate",
            "owner_id": "owner-calculate",
            "task": "Calcule 1+1",
            "state": {
                "messages": [
                    {"role": "system", "content": "Use a ferramenta de cálculo quando necessário."},
                    {"role": "user", "content": "Calcule 1+1"},
                ],
                "conversation_id": "conversation-456",
            },
        },
        checkpoint,
        no,
        no,
    )

    assert result.status == "completed"
    assert result.state["reply"] == "O cálculo foi confirmado: 2."
    assert len(checkpoints) == 2
    assert checkpoints[0]["pending_tool"]["name"] == "calculate"
    assert checkpoints[1]["pending_tool"] is None



@pytest.mark.asyncio
async def test_multi_agent_specialist_executes_real_scoped_search_tool(monkeypatch):
    from app import main

    install_fake_model_client(
        monkeypatch,
        [
            '{"assignments":[{"role":"researcher","task":"Pesquise a arquitetura atual da ADA-M."}]}',
            '{"tool":"web_search","args":{"query":"ADA-M arquitetura","limit":3}}',
            "Encontrei uma fonte documental e usei o resultado da pesquisa para responder.",
            "Relatório consolidado com base no resultado recebido do pesquisador.",
        ],
    )
    monkeypatch.setattr(main, "USE_ANTHROPIC", False)
    monkeypatch.setattr(main, "INFERX_BASE_URL", "")
    monkeypatch.setattr(main, "INFERX_MODEL", "")
    monkeypatch.setattr(main, "INFERX_API_KEY", "")
    monkeypatch.setattr(main, "MODEL_BASE_URL", "http://127.0.0.1:11434/v1")
    monkeypatch.setattr(main, "MODEL_NAME", "gemma4:31b")
    monkeypatch.setattr(main, "OPENAI_API_KEY", "test-key")

    search_calls = []

    async def fake_search(query, limit):
        search_calls.append((query, limit))
        return {
            "ok": True,
            "results": [{
                "title": "Documentação de arquitetura",
                "url": "https://example.com/ada-m-architecture",
                "snippet": "Fonte retornada pela ferramenta de pesquisa.",
            }],
        }

    monkeypatch.setattr(main, "tool_web_search", fake_search)

    runner = build_agent_job_runner()

    async def checkpoint(_state):
        return None

    async def no():
        return False

    result = await runner(
        {
            "id": "job-multi-agent-tools",
            "owner_id": "owner-multi-agent-tools",
            "task": "Use uma equipe de agentes para pesquisar a arquitetura da ADA-M.",
            "state": {
                "messages": [
                    {"role": "system", "content": "Responda em português."},
                    {"role": "user", "content": "Use uma equipe de agentes para pesquisar a arquitetura da ADA-M."},
                ],
                "conversation_id": "conversation-multi-agent-tools",
            },
        },
        checkpoint,
        no,
        no,
    )

    assert result.status == "completed"
    assert search_calls == [("ADA-M arquitetura", 3)]
    events = result.state["events"]
    assert any(event.get("event") == "multi_agent_tool_started" for event in events)
    assert any(
        event.get("event") == "multi_agent_tool_completed" and event.get("ok") is True
        for event in events
    )
    completed = next(event for event in events if event.get("event") == "multi_agent_completed")
    assert completed["successful"] == 1
    assert completed["tool_calls"] == 1
    assert len(completed["tool_evidence"]) == 1
    evidence = completed["tool_evidence"][0]
    assert evidence["role"] == "researcher"
    assert evidence["tool"] == "web_search"
    assert evidence["execution_confirmed"] is True
    assert evidence["urls"] == ["https://example.com/ada-m-architecture"]
    assert result.state["reply"] == "Relatório consolidado com base no resultado recebido do pesquisador."
    assert any(
        "RESULTADOS VERIFICÁVEIS DOS AGENTES ESPECIALIZADOS" in str(message.get("content", ""))
        for message in result.state["messages"]
    )
