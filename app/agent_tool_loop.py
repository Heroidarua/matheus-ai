"""Shared execution of a validated agent tool call."""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from app.agent_runtime_helpers import build_tool_execution_event


@dataclass(slots=True)
class AgentToolCallContext:
    task: str
    model_name: str
    messages: list[dict[str, Any]]
    events: list[dict[str, Any]]
    state: dict[str, Any]
    data: dict[str, Any]
    executor: Any
    persist_job: Callable[[str], Awaitable[None]]
    stop_if_cancelled: Callable[[], Awaitable[bool]]
    publish_progress: Callable[[dict[str, Any]], None]
    is_file_creation_request: Callable[[str], bool]
    is_document_download_request: Callable[[str], bool]
    log: Callable[[str], None] = print
    cancellation_requested: Callable[[], Awaitable[bool]] | None = None
    shutdown_requested: Callable[[], Awaitable[bool]] | None = None


@dataclass(frozen=True, slots=True)
class AgentToolCallResult:
    reply: str
    data: dict[str, Any]


async def execute_agent_tool_call(
    ctx: AgentToolCallContext,
    name: str,
    args: dict[str, Any],
    assistant_content: str,
) -> AgentToolCallResult | None:
    """Persist intent, execute one tool, record evidence, and checkpoint outcome.

    None means the caller should continue the model loop. A result means the
    task has reached a terminal response (for example cancellation or file save).
    """
    messages = ctx.messages
    state = ctx.state
    messages.append({"role": "assistant", "content": assistant_content})
    state["pending_tool"] = {"name": name, "args": args}
    state["step_count"] = int(state.get("step_count", 0)) + 1
    if name == "terminal":
        state["terminal_calls_total"] = int(state.get("terminal_calls_total", 0)) + 1
        state["terminal_calls_this_run"] = int(state.get("terminal_calls_this_run", 0)) + 1
    await ctx.persist_job("running")
    if ctx.cancellation_requested and await ctx.cancellation_requested():
        state["pending_tool"] = None
        await ctx.persist_job("cancelled")
        return AgentToolCallResult(
            "🛑 **Tarefa cancelada.** A execução foi interrompida antes de iniciar a ferramenta.",
            {"model": ctx.model_name, "cancelled": True},
        )

    if ctx.shutdown_requested and await ctx.shutdown_requested():
        state["pending_tool"] = None
        state["pause_reason"] = "Worker encerrado para manutenção antes da execução da ferramenta."
        await ctx.persist_job("paused")
        return AgentToolCallResult(
            "🟡 **Tarefa pausada para manutenção.** Nenhuma ferramenta foi iniciada; o checkpoint foi preservado para retomada.",
            {"model": ctx.model_name, "shutdown": True},
        )

    if await ctx.stop_if_cancelled():
        state["pending_tool"] = None

        if ctx.cancellation_requested and await ctx.cancellation_requested():
            await ctx.persist_job("cancelled")
            return AgentToolCallResult(
                "🛑 **Tarefa cancelada.** A execução foi interrompida antes de iniciar a ferramenta.",
                {"model": ctx.model_name, "cancelled": True},
            )

        if ctx.shutdown_requested and await ctx.shutdown_requested():
            state["pause_reason"] = "Worker encerrado para manutenção antes da execução da ferramenta."
            await ctx.persist_job("paused")
            return AgentToolCallResult(
                "🟡 **Tarefa pausada para manutenção.** Nenhuma ferramenta foi iniciada; o checkpoint foi preservado para retomada.",
                {"model": ctx.model_name, "shutdown": True},
            )

        await ctx.persist_job("cancelled")
        return AgentToolCallResult(
            "🛑 **Tarefa cancelada.** A execução foi interrompida antes de iniciar a ferramenta.",
            {"model": ctx.model_name, "cancelled": True},
        )

    try:
        result = await ctx.executor.execute(name, args)
    except Exception as exc:
        result = {
            "ok": False,
            "uncertain": name in {"terminal", "browser", "create_file", "spiderfoot_scan"},
            "error": f"Ferramenta interrompida ({type(exc).__name__}); resultado não confirmado.",
        }
    if name != "terminal":
        ok = bool(result.get("ok", True)) if isinstance(result, dict) else True
        ctx.publish_progress({
            "event": "progress", "phase": "agent_step_result", "tool": name,
            "ok": ok,
            "status": "Concluído — resultado confirmado" if ok else "Falhou — ferramenta retornou erro",
        })
    ctx.log(f"[webloop] tool={name} -> {str(result)[:160]}")
    messages.append({
        "role": "user",
        "content": "Resultado da ferramenta:\n" + json.dumps(result, ensure_ascii=False),
    })
    ctx.events.append(build_tool_execution_event(name, args, result, state["step_count"]))

    if isinstance(result, dict) and result.get("uncertain"):
        state["pause_reason"] = (
            f"O resultado da ferramenta {name} é incerto. A ação pode ter ocorrido; "
            "ela não será repetida automaticamente."
        )
        ctx.publish_progress({
            "event": "progress",
            "phase": "agent_step_result",
            "tool": name,
            "ok": False,
            "uncertain": True,
            "status": "Resultado incerto — tarefa pausada para conferência; não repeti a ação.",
        })
        await ctx.persist_job("paused")
        return AgentToolCallResult(
            "⚠️ **Tarefa pausada por segurança.** A ferramenta pode ter executado a ação, "
            "mas a conexão caiu antes da confirmação. Não vou repetir essa ação automaticamente. "
            "Confira o estado no destino antes de decidir como continuar.",
            {
                "model": ctx.model_name,
                "tool_outcome_uncertain": True,
                "generated_files": state.get("generated_files", []),
            },
        )

    file_task = (
        ctx.is_file_creation_request(str(ctx.task))
        or ctx.is_document_download_request(str(ctx.task))
    )
    if name == "create_file" and isinstance(result, dict) and result.get("ok") and file_task:
        file_info = result.get("file") or {}
        confirmed_name = str(file_info.get("file_name") or args.get("name") or "arquivo")
        final_text = (
            f"✅ Arquivo **{confirmed_name}** criado e salvo com sucesso. "
            "O link para baixar está disponível logo abaixo desta resposta."
        )
        messages.append({"role": "assistant", "content": final_text})
        state["pending_tool"] = None
        ctx.data["generated_files"] = state.get("generated_files", [])
        if await ctx.stop_if_cancelled():
            return AgentToolCallResult(
                "🛑 **Tarefa cancelada.** A ferramenta terminou e o arquivo foi salvo; nenhuma nova etapa será iniciada.",
                {"model": ctx.model_name, "cancelled": True,
                 "generated_files": state.get("generated_files", [])},
            )
        ctx.publish_progress({
            "event": "progress", "phase": "agent_step_result", "tool": "create_file",
            "ok": True, "status": "Arquivo salvo; tarefa concluída.",
        })
        await ctx.persist_job("completed")
        return AgentToolCallResult(final_text, ctx.data)

    state["pending_tool"] = None
    await ctx.persist_job("running")
    return None
