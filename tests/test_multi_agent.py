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



def test_specialist_tool_permissions_are_role_scoped_and_read_only():
    from app.multi_agent import specialist_tool_is_allowed

    assert specialist_tool_is_allowed("researcher", "web_search", {"query": "ADA-M"})
    assert specialist_tool_is_allowed("developer", "web_fetch", {"url": "https://example.com"})
    assert not specialist_tool_is_allowed("developer", "web_search", {"query": "x"})
    assert specialist_tool_is_allowed("tester", "browser", {"action": "inspect"})
    assert not specialist_tool_is_allowed("tester", "web_search", {"query": "x"})
    assert not specialist_tool_is_allowed("auditor", "terminal", {"command": "id"})
    assert not specialist_tool_is_allowed("developer", "browser", {"action": "click", "selector": "#go"})
    assert not specialist_tool_is_allowed("developer", "browser", {"action": "fill", "index": 0, "text": "x"})
    assert not specialist_tool_is_allowed("unknown", "web_search", {"query": "x"})


def test_specialist_prompt_documents_actual_restricted_capabilities():
    from app.multi_agent import specialist_tool_prompt

    prompt = specialist_tool_prompt("tester")
    assert "web_fetch" in prompt
    assert "inspect" in prompt
    assert "terminal" in prompt.casefold()
    assert "somente leitura" in prompt
    with pytest.raises(ValueError):
        specialist_tool_prompt("unknown")



def test_multi_agent_audit_redacts_secrets_and_url_query_values():
    from app.multi_agent import audit_safe_value, audit_tool_evidence

    safe = audit_safe_value({
        "api_key": "do-not-leak",
        "url": "https://example.com/path?access_token=secret-value",
        "nested": {"password": "hidden", "query": "public"},
    })
    assert safe["api_key"] == "[REDACTED]"
    assert "secret-value" not in safe["url"]
    assert safe["nested"]["password"] == "[REDACTED]"
    assert safe["nested"]["query"] == "public"

    evidence = audit_tool_evidence(
        "web_search",
        {"query": "ADA-M", "authorization": "Bearer hidden"},
        {"ok": True, "results": [{"url": "https://example.com/source?key=hidden"}]},
    )
    assert evidence["arguments"]["authorization"] == "[REDACTED]"
    assert "hidden" not in evidence["result_preview"]
    assert evidence["urls"] == ["https://example.com/source[query-redacted]"]
