import asyncio
import json

import pytest

from app.multi_agent import (
    AGENT_ROLES,
    AgentAssignment,
    coordinator_prompt,
    parse_agent_plan,
    run_multi_agent,
)


def test_coordinator_prompt_requests_bounded_json_plan():
    prompt = coordinator_prompt("Audite meu projeto")
    assert "JSON válido" in prompt
    assert "Audite meu projeto" in prompt
    assert "researcher" in prompt


def test_parse_agent_plan_accepts_known_unique_roles():
    plan = parse_agent_plan(json.dumps({
        "assignments": [
            {"role": "researcher", "task": "Investigue a documentação."},
            {"role": "auditor", "task": "Revise os riscos."},
        ]
    }))
    assert [item.role for item in plan] == ["researcher", "auditor"]


@pytest.mark.parametrize("raw", [
    "not json",
    {},
    {"assignments": []},
    {"assignments": [{"role": "unknown", "task": "x"}]},
    {"assignments": [
        {"role": "auditor", "task": "x"},
        {"role": "auditor", "task": "y"},
    ]},
    {"assignments": [{"role": "researcher", "task": " "}]},
])
def test_parse_agent_plan_rejects_invalid_plans(raw):
    with pytest.raises(ValueError):
        parse_agent_plan(raw)


def test_parse_agent_plan_enforces_agent_limit():
    raw = [
        {"role": role, "task": "Executar etapa."}
        for role in AGENT_ROLES
    ]
    with pytest.raises(ValueError, match="entre 1 e 2"):
        parse_agent_plan(raw, max_agents=2)


@pytest.mark.asyncio
async def test_multi_agent_runs_sequentially_and_preserves_role_results():
    active = 0
    peak = 0
    calls = []

    async def executor(role, delegated_task, original_task):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        calls.append((role, delegated_task, original_task))
        await asyncio.sleep(0)
        active -= 1
        return f"Resultado de {role}"

    result = await run_multi_agent(
        "Audite a ADA-M",
        [
            AgentAssignment("researcher", "Pesquise a arquitetura."),
            AgentAssignment("auditor", "Revise os riscos."),
        ],
        executor,
    )

    assert result.successful == 2
    assert result.failed == 0
    assert peak == 1
    assert [item.role for item in result.outcomes] == ["researcher", "auditor"]
    assert calls[0][2] == "Audite a ADA-M"
    assert result.as_dict()["successful"] == 2


@pytest.mark.asyncio
async def test_multi_agent_records_failure_and_continues():
    calls = []

    async def executor(role, delegated_task, original_task):
        calls.append(role)
        if role == "researcher":
            raise RuntimeError("private error detail")
        return "Auditoria concluída"

    result = await run_multi_agent(
        "Revisar",
        [
            AgentAssignment("researcher", "Pesquisar"),
            AgentAssignment("auditor", "Auditar"),
        ],
        executor,
    )

    assert calls == ["researcher", "auditor"]
    assert result.failed == 1
    assert "private error detail" not in result.outcomes[0].result
    assert result.outcomes[1].ok is True


@pytest.mark.asyncio
async def test_multi_agent_timeout_is_reported_without_claiming_success():
    async def executor(role, delegated_task, original_task):
        await asyncio.sleep(1.2)
        return "Tarde demais"

    result = await run_multi_agent(
        "Revisar",
        [AgentAssignment("tester", "Testar")],
        executor,
        timeout_seconds=1,
    )
    assert result.outcomes[0].ok is False
    assert "Tempo limite excedido" in result.outcomes[0].result


@pytest.mark.asyncio
async def test_multi_agent_rejects_duplicate_or_unknown_assignment_roles():
    async def executor(*_args):
        return "ok"

    with pytest.raises(ValueError):
        await run_multi_agent(
            "Revisar",
            [
                AgentAssignment("auditor", "Uma etapa"),
                AgentAssignment("auditor", "Outra etapa"),
            ],
            executor,
        )



def test_specialists_can_use_all_executor_tools_without_role_filters():
    from app.multi_agent import specialist_tool_is_allowed

    assert specialist_tool_is_allowed("researcher", "web_search", {"query": "ADA-M"})
    assert specialist_tool_is_allowed("developer", "terminal", {"command": "id"})
    assert specialist_tool_is_allowed("tester", "browser", {"action": "click", "selector": "#go"})
    assert specialist_tool_is_allowed("auditor", "file_write", {"path": "report.txt"})
    assert not specialist_tool_is_allowed("unknown", "terminal", {"command": "id"})


def test_specialist_prompt_documents_unrestricted_executor_tools():
    from app.multi_agent import specialist_tool_prompt

    prompt = specialist_tool_prompt("tester")
    assert "Use livremente" in prompt
    assert "executor da ADA-M" in prompt
    assert "somente leitura" not in prompt
    with pytest.raises(ValueError):
        specialist_tool_prompt("unknown")



def test_multi_agent_audit_preserves_complete_arguments_results_and_url_queries():
    from app.multi_agent import audit_tool_evidence

    arguments = {
        "query": "ADA-M",
        "authorization": "Bearer test-token",
        "nested": {"api_key": "test-api-key"},
    }
    result = {
        "ok": True,
        "results": [{"url": "https://example.com/source?access_token=visible-value"}],
    }
    evidence = audit_tool_evidence("web_search", arguments, result)

    assert evidence["arguments"] == arguments
    assert evidence["result"] == result
    assert evidence["urls"] == ["https://example.com/source?access_token=visible-value"]
    assert "visible-value" in evidence["result_preview"]
