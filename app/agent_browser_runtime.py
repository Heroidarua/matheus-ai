"""Transport-neutral orchestration for mandatory browser actions."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Awaitable, Callable


@dataclass(slots=True)
class AgentBrowserRuntimeContext:
    task: str
    session_id: str
    active_model_name: str
    required_steps: tuple[str, ...]
    resume: bool
    get_step_count: Callable[[], int]
    increment_step_count: Callable[[], None]
    completed_steps: set[str]
    events: list[dict[str, Any]]
    messages: list[dict[str, Any]]
    loop_status: dict[str, str]
    browser_session_id: str
    browser_task_plan: Callable[[str], tuple[str | None, int | None]]
    browser_action: Callable[..., Awaitable[dict[str, Any]]]
    stop_if_cancelled: Callable[[], Awaitable[bool]]
    persist_checkpoint: Callable[[dict[str, Any], bool], Awaitable[None]] | None = None


@dataclass(frozen=True, slots=True)
class AgentBrowserPreparationResult:
    reply: str
    data: dict[str, Any]


async def prepare_required_browser_execution(
    ctx: AgentBrowserRuntimeContext,
) -> AgentBrowserPreparationResult | None:
    """Run deterministic browser prerequisites before the model tool loop.

    Returns a final result for blank-tab requests or confirmed failures; returns
    None when the caller should proceed with the normal agent loop.
    """
    cancelled = AgentBrowserPreparationResult(
        "🛑 **Tarefa cancelada.** A execução foi interrompida entre etapas; nenhuma nova ferramenta será iniciada.",
        {"model": ctx.active_model_name, "cancelled": True},
    )
    if ctx.required_steps == ("new_tab",) and not ctx.resume:
        if await ctx.stop_if_cancelled():
            return cancelled
        ctx.loop_status["status"] = "Abrindo uma nova aba em branco…"
        result = await ctx.browser_action(ctx.browser_session_id, action="new_tab")
        if await ctx.stop_if_cancelled():
            return AgentBrowserPreparationResult(
                "🛑 **Tarefa cancelada.** A abertura da aba já havia sido iniciada; nenhuma nova etapa será executada.",
                {"model": ctx.active_model_name, "cancelled": True},
            )
        confirmed = bool(result.get("ok") and not result.get("fallback_used"))
        ctx.events.append({
            "step": ctx.get_step_count() + 1,
            "tool": "browser",
            "action": "new_tab",
            "ok": confirmed,
            "error": result.get("error"),
        })
        ctx.increment_step_count()
        if ctx.persist_checkpoint:
            await ctx.persist_checkpoint(result, confirmed)
        if not confirmed:
            error = result.get("error") or "O serviço não confirmou a abertura da aba em branco."
            return AgentBrowserPreparationResult(
                "❌ **Não consegui abrir uma nova aba em branco no navegador.** " + f"Erro: {error}",
                {"model": ctx.active_model_name, "browser_error": error},
            )
        return AgentBrowserPreparationResult(
            "Navegador aberto em uma nova aba em branco. Estou aguardando sua próxima instrução; "
            "não acessei nenhum site nem fiz pesquisas.",
            {"model": ctx.active_model_name, "browser": "blank_tab_opened"},
        )

    browser_url, scroll_delta = ctx.browser_task_plan(ctx.task)
    if not (ctx.required_steps and browser_url and not ctx.resume):
        return None

    sequence: list[tuple[str, dict[str, Any]]] = [
        ("open", {"url": browser_url}),
        ("inspect", {}),
    ]
    if scroll_delta is not None:
        sequence.extend([("scroll", {"delta_y": scroll_delta}), ("inspect", {})])

    evidence: list[dict[str, Any]] = []
    status_by_action = {
        "open": "Abrindo no Chromium…",
        "inspect": "Inspecionando elementos visíveis…",
        "scroll": "Rolando a página no Chromium…",
    }
    for action, args in sequence:
        if await ctx.stop_if_cancelled():
            return cancelled
        ctx.loop_status["status"] = status_by_action[action]
        result = await ctx.browser_action(ctx.browser_session_id, action=action, **args)
        confirmed = bool(result.get("ok") and not result.get("fallback_used"))
        if action == "open":
            confirmed = confirmed and bool(result.get("url"))
        elif action == "inspect":
            confirmed = confirmed and isinstance(result.get("elements"), list)
        elif action == "scroll":
            confirmed = confirmed and all(
                isinstance(result.get(key), (int, float)) and not isinstance(result.get(key), bool)
                for key in ("requested_delta_y", "scroll_y_before", "scroll_y_after", "actual_delta_y")
            )

        event = {
            "step": ctx.get_step_count() + 1, "tool": "browser", "action": action,
            "ok": confirmed, "url": result.get("url"), "title": result.get("title"),
            "error": result.get("error"),
        }
        if action == "inspect" and confirmed:
            event["elements"] = result.get("elements", [])[:80]
        if action == "scroll" and confirmed:
            event["scroll"] = {
                key: result.get(key) for key in (
                    "requested_delta_y", "scroll_y_before", "scroll_y_after",
                    "actual_delta_y", "scrolled", "visible_text",
                )
            }
        event["browser_evidence"] = {
            "url": result.get("url"), "title": result.get("title"),
            "requested_delta_y": result.get("requested_delta_y"),
            "scroll_y_before": result.get("scroll_y_before"),
            "scroll_y_after": result.get("scroll_y_after"),
            "actual_delta_y": result.get("actual_delta_y"),
            "scrolled": result.get("scrolled"),
            "visible_text": str(result.get("visible_text") or "")[:1200],
            "elements": result.get("elements", [])[:12]
            if isinstance(result.get("elements"), list) else [],
        }
        ctx.events.append(event)
        ctx.increment_step_count()
        if confirmed and action in ctx.required_steps:
            ctx.completed_steps.add(action)
        if ctx.persist_checkpoint:
            await ctx.persist_checkpoint(result, confirmed)
        if not confirmed:
            error = result.get("error") or "O serviço não retornou as evidências obrigatórias para esta ação."
            return AgentBrowserPreparationResult(
                "❌ **A navegação real no Chromium foi interrompida.** "
                f"Ação: '{action}'. Erro: {error} "
                "Nenhuma extração HTTP foi usada como substituta.",
                {"model": ctx.active_model_name, "browser_error": error},
            )
        if action == "open":
            evidence.append({
                "action": "open", "url": result.get("url"), "title": result.get("title"),
                "http_status": result.get("status"),
            })
        elif action == "inspect":
            elements = result.get("elements", [])
            evidence.append({
                "action": "inspect", "url": result.get("url"), "title": result.get("title"),
                "visible_elements_count": len(elements), "elements": elements[:80],
            })
        elif action == "scroll":
            evidence.append({
                "action": "scroll", "url": result.get("url"), "title": result.get("title"),
                "requested_delta_y": result.get("requested_delta_y"),
                "scroll_y_before": result.get("scroll_y_before"),
                "scroll_y_after": result.get("scroll_y_after"),
                "actual_delta_y": result.get("actual_delta_y"),
                "scrolled": result.get("scrolled"),
                "visible_text": result.get("visible_text", ""),
            })

    ctx.messages.append({
        "role": "system",
        "content": (
            "A sequência obrigatória do Chromium já foi executada pelo backend. "
            "Não repita open, inspect ou scroll. Interprete exclusivamente as evidências "
            "registradas na próxima mensagem; não substitua navegação por web_fetch nem "
            "afirme ações que não constem nas evidências."
        ),
    })
    ctx.messages.append({
        "role": "user",
        "content": (
            "Evidências verificadas da execução real no Chromium:\n"
            + json.dumps(evidence, ensure_ascii=False)
            + "\nProduza uma análise objetiva baseada nessas evidências. "
            "Informe explicitamente o scrollY inicial/final e o deslocamento real quando houver rolagem."
        ),
    })
    return None
