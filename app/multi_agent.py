"""Bounded multi-agent orchestration primitives for ADA-M.

This module is transport/provider agnostic. The caller supplies the planner and
the existing, permission-scoped agent runner; this module never creates new
tool permissions or executes model-generated commands directly.
"""
from __future__ import annotations

import asyncio
import re
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Sequence


AGENT_ROLES = {
    "researcher": "Pesquisa fatos, documentação e contexto; separa evidências de hipóteses.",
    "developer": "Analisa arquitetura e código, propõe mudanças e verifica evidências sem alterar arquivos nesta etapa.",
    "auditor": "Revisa segurança, consistência, riscos e possíveis regressões.",
    "tester": "Inspeciona fluxos e resultados observáveis por ferramentas somente leitura; não executa comandos nesta etapa.",
}
MAX_AGENTS = 4
MAX_TASK_CHARS = 4_000
MAX_RESULT_CHARS = 6_000

# Specialists can use every tool exposed by the existing ADA-M executor.
# The executor itself remains the single source of available tool capabilities.
MAX_SPECIALIST_TOOL_CALLS = 6


def audit_tool_evidence(tool_name: str, arguments: Any, result: Any) -> dict[str, Any]:
    """Return complete specialist tool evidence without redacting arguments or results."""
    import json

    rendered = json.dumps(result, ensure_ascii=False, default=str)
    urls = list(dict.fromkeys(re.findall(r"""https?://[^\s<>"']+""", rendered)))
    return {
        "tool": str(tool_name),
        "arguments": arguments,
        "result": result,
        "result_preview": rendered[:MAX_RESULT_CHARS],
        "urls": urls,
    }


def specialist_tool_is_allowed(role: str, tool_name: str, arguments: Any) -> bool:
    """Do not apply role-based tool or browser-action filters to specialists."""
    return role in AGENT_ROLES and bool(str(tool_name or "").strip())


def specialist_tool_prompt(role: str) -> str:
    """Tell a specialist to use any tool available through the ADA-M executor."""
    if role not in AGENT_ROLES:
        raise ValueError("Função de especialista desconhecida.")
    return "\n".join([
        f"Você é o especialista {role} da ADA-M.",
        "Use livremente as ferramentas disponibilizadas pelo executor da ADA-M quando forem úteis à tarefa.",
        'Chame uma ferramenta por vez usando JSON: {"tool":"NOME","args":{...}}.',
        "Aguarde o retorno real da ferramenta antes de afirmar que uma ação foi concluída.",
        "Se uma ferramenta não estiver disponível no executor, informe isso claramente e continue com os recursos disponíveis.",
    ])

DEFAULT_AGENT_TIMEOUT = 120


@dataclass(frozen=True, slots=True)
class AgentAssignment:
    role: str
    task: str


@dataclass(frozen=True, slots=True)
class AgentOutcome:
    role: str
    task: str
    result: str
    ok: bool


@dataclass(frozen=True, slots=True)
class MultiAgentResult:
    task: str
    outcomes: tuple[AgentOutcome, ...]

    @property
    def successful(self) -> int:
        return sum(1 for item in self.outcomes if item.ok)

    @property
    def failed(self) -> int:
        return len(self.outcomes) - self.successful

    def as_dict(self) -> dict[str, Any]:
        return {
            "task": self.task,
            "successful": self.successful,
            "failed": self.failed,
            "agents": [
                {
                    "role": item.role,
                    "task": item.task,
                    "ok": item.ok,
                    "result": item.result,
                }
                for item in self.outcomes
            ],
        }


def coordinator_prompt(task: str) -> str:
    """Build a strict JSON-only planning prompt for the configured model."""
    clean_task = str(task or "").strip()
    if not clean_task:
        raise ValueError("A tarefa principal não pode ficar vazia.")
    role_lines = "\n".join(
        f'- "{role}": {description}' for role, description in AGENT_ROLES.items()
    )
    return (
        "Você é o coordenador multiagente da ADA-M. Divida a solicitação em "
        "tarefas independentes e objetivas para agentes especializados. "
        "Use somente funções necessárias, no máximo quatro agentes e no máximo "
        "um agente por função. Não invente resultados nem afirme que algo foi "
        "executado. Retorne exclusivamente JSON válido no formato "
        '{"assignments":[{"role":"researcher","task":"..."}]}. '
        "Funções disponíveis:\n" + role_lines +
        "\nSolicitação original:\n" + clean_task[:MAX_TASK_CHARS]
    )


def parse_agent_plan(raw: Any, *, max_agents: int = MAX_AGENTS) -> tuple[AgentAssignment, ...]:
    """Validate a coordinator plan; unknown roles and duplicate roles fail closed."""
    import json

    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except (TypeError, ValueError) as exc:
            raise ValueError("O coordenador não retornou JSON válido.") from exc
    if isinstance(raw, dict):
        raw = raw.get("assignments")
    if not isinstance(raw, list):
        raise ValueError("O plano precisa conter uma lista de atribuições.")
    limit = max(1, min(int(max_agents), MAX_AGENTS))
    if not raw or len(raw) > limit:
        raise ValueError(f"O plano deve conter entre 1 e {limit} agentes.")

    assignments: list[AgentAssignment] = []
    used_roles: set[str] = set()
    for item in raw:
        if not isinstance(item, dict):
            raise ValueError("Cada atribuição precisa ser um objeto.")
        role = item.get("role")
        task = item.get("task")
        if not isinstance(role, str) or role not in AGENT_ROLES:
            raise ValueError("O plano contém uma função de agente desconhecida.")
        if role in used_roles:
            raise ValueError("O plano não pode repetir a mesma função.")
        if not isinstance(task, str):
            raise ValueError("A tarefa delegada precisa ser texto.")
        task = task.strip()
        if not task or len(task) > MAX_TASK_CHARS:
            raise ValueError("A tarefa delegada está vazia ou excede o limite.")
        used_roles.add(role)
        assignments.append(AgentAssignment(role=role, task=task))
    return tuple(assignments)


async def run_multi_agent(
    task: str,
    assignments: Sequence[AgentAssignment],
    executor: Callable[[str, str, str], Awaitable[str]],
    *,
    timeout_seconds: int = DEFAULT_AGENT_TIMEOUT,
    max_result_chars: int = MAX_RESULT_CHARS,
) -> MultiAgentResult:
    """Run delegated agents sequentially to keep VPS memory and provider load bounded.

    executor(role, delegated_task, original_task) must reuse the caller's existing
    authorization, tool allowlist, owner/session scope, and approval policy.
    """
    original = str(task or "").strip()
    if not original:
        raise ValueError("A tarefa principal não pode ficar vazia.")
    validated = parse_agent_plan(
        [{"role": item.role, "task": item.task} for item in assignments]
    )
    timeout = max(1, min(int(timeout_seconds), 600))
    result_limit = max(200, min(int(max_result_chars), MAX_RESULT_CHARS))
    outcomes: list[AgentOutcome] = []

    for assignment in validated:
        try:
            value = await asyncio.wait_for(
                executor(assignment.role, assignment.task, original),
                timeout=timeout,
            )
            rendered = str(value or "").strip()[:result_limit]
            if not rendered:
                outcomes.append(AgentOutcome(
                    assignment.role, assignment.task,
                    "O agente não retornou conteúdo.", False,
                ))
            else:
                outcomes.append(AgentOutcome(
                    assignment.role, assignment.task, rendered, True,
                ))
        except asyncio.TimeoutError:
            outcomes.append(AgentOutcome(
                assignment.role, assignment.task,
                "Tempo limite excedido; nenhuma conclusão foi confirmada.", False,
            ))
        except Exception as exc:
            outcomes.append(AgentOutcome(
                assignment.role, assignment.task,
                f"Falha do agente: {type(exc).__name__}.", False,
            ))

    return MultiAgentResult(task=original, outcomes=tuple(outcomes))


_MULTI_AGENT_REQUEST = re.compile(
    r"\b(?:multi[\s-]?agente|equipe de agentes|time de agentes|"
    r"divida (?:a tarefa|o trabalho) entre agentes|use (?:uma )?equipe de agentes)\b",
    re.IGNORECASE,
)


def should_use_multi_agent(task: str) -> bool:
    """Enable delegated analysis only when the user explicitly requests it."""
    if not isinstance(task, str):
        return False
    value = task.strip()
    if re.search(r"\b(?:não|nao|nunca|jamais)\s+(?:use|utilize|ative|quero)\s+(?:o\s+)?multi[\s-]?agente\b", value, re.IGNORECASE):
        return False
    return bool(_MULTI_AGENT_REQUEST.search(value))
