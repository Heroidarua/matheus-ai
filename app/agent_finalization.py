"""Transport-neutral finalization of an agent runtime turn."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from app.agent_runner import AgentTurnResult, request_agent_turn


@dataclass(slots=True)
class AgentFinalizationContext:
    messages: list[dict[str, Any]]
    request_model: Callable[[list[dict[str, Any]], bool], Awaitable[Any]]
    parse_tool_call: Callable[[str], Any]
    required_browser_steps: list[str]
    events: list[dict[str, Any]]
    pause_reason: str | None
    budget_exhausted: bool
    job_id: str | None
    persist_job: Callable[[str], Awaitable[None]]
    generated_files: list[dict[str, Any]]


async def finalize_agent_runtime_turn(ctx: AgentFinalizationContext) -> tuple[str, dict[str, Any]]:
    """Ask for a final tool-free answer and persist the terminal/checkpoint state."""
    if ctx.pause_reason:
        ctx.messages.append({
            "role": "system",
            "content": (
                "A tarefa foi pausada por limite de execução. Não faça novas chamadas de ferramenta agora. "
                "Resuma apenas o que foi confirmado, informe a próxima etapa pendente e diga ao usuário que pode enviar 'continuar'. "
                "Não declare conclusão."
            ),
        })
        terminal_status = "budget_exhausted" if ctx.budget_exhausted else "paused"
        await ctx.persist_job(terminal_status)
    else:
        terminal_status = "completed"
        ctx.messages.append({
            "role": "system",
            "content": (
                "Limite de rodadas/ferramentas atingido. Pare de executar ações e responda agora. "
                "Resuma somente o que foi confirmado pelos resultados das ferramentas, informe testes e erros reais "
                "e liste claramente qualquer etapa que ficou pendente. Nunca declare sucesso sem evidência."
            ),
        })

    turn: AgentTurnResult = await request_agent_turn(
        ctx.request_model, ctx.messages, use_tools=False,
        parse_tool_call=ctx.parse_tool_call,
    )
    data = turn.data
    final_text = turn.content.strip()

    if ctx.required_browser_steps:
        evidence_lines = ["**Comprovação técnica do Chromium**"]
        for action in ctx.required_browser_steps:
            event = next((
                item for item in reversed(ctx.events)
                if item.get("tool") == "browser"
                and item.get("action") == action
                and item.get("ok")
            ), None)
            evidence = (event or {}).get("browser_evidence") or {}
            if not event:
                evidence_lines.append(f"- {action}: não confirmado pelo serviço Chromium.")
            elif action == "scroll":
                evidence_lines.append(
                    "- scroll: solicitado "
                    f"{evidence.get('requested_delta_y')} px; scrollY "
                    f"{evidence.get('scroll_y_before')} → {evidence.get('scroll_y_after')}; "
                    f"deslocamento real {evidence.get('actual_delta_y')} px."
                )
                if evidence.get("visible_text"):
                    evidence_lines.append(
                        "  Trecho visível após a rolagem: "
                        + evidence["visible_text"][:800].replace("\\n", " | ")
                    )
            elif action == "inspect":
                elements = evidence.get("elements") or []
                evidence_lines.append(
                    f"- inspect: {len(elements)} elementos visíveis registrados (amostra de até 12)."
                )
                for element in elements[:8]:
                    label = str(element.get("text") or element.get("aria_label") or "").strip()
                    evidence_lines.append(
                        f"  • {element.get('tag', 'elemento')}: {label[:120] or '(sem texto)'}"
                    )
            elif action == "open":
                evidence_lines.append(
                    f"- open: página aberta; título: {evidence.get('title') or '(sem título)'}; "
                    f"URL: {evidence.get('url') or '(não retornada)'}."
                )
        final_text = (final_text + "\\n\\n" if final_text else "") + "\\n".join(evidence_lines)

    if ctx.pause_reason:
        final_text = (final_text + "\\n\\n" if final_text else "") + (
            "🟡 **Tarefa pausada com checkpoint salvo.** "
            + ctx.pause_reason
            + " Envie **continuar** para retomar do ponto salvo. Consulte /tarefas ou /historico terminal para ver o progresso."
        )
        if ctx.job_id:
            ctx.messages.append({"role": "assistant", "content": final_text})
            await ctx.persist_job(terminal_status)
    elif ctx.job_id:
        ctx.messages.append({"role": "assistant", "content": final_text})
        await ctx.persist_job("completed")

    data["generated_files"] = ctx.generated_files
    return final_text, data
