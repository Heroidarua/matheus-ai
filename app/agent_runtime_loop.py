"""Transport-neutral model/tool orchestration shared by chat and background workers.

The caller supplies policy and side-effect callbacks. This module owns the
turn loop only; it has no FastAPI, Request, cookies, SSE, or database imports.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from app.agent_runner import AgentTurnResult, request_agent_turn


@dataclass(frozen=True, slots=True)
class AgentRuntimeLoopResult:
    reply: str
    data: dict[str, Any]


@dataclass(slots=True)
class AgentRuntimeLoopContext:
    task: str
    messages: list[dict[str, Any]]
    request_turn: Callable[[list[dict[str, Any]], bool], Awaitable[Any]]
    parse_tool_call: Callable[[str], Any]
    stop_requested: Callable[[], Awaitable[bool]]
    resolve_no_tool_call: Callable[[AgentTurnResult], Awaitable[tuple[bool, str, dict[str, Any]]]]
    execute_tool_call: Callable[[str, dict[str, Any], str, dict[str, Any]], Awaitable[tuple[bool, str, dict[str, Any]]]]
    is_file_creation_request: Callable[[str], bool]
    is_document_download_request: Callable[[str], bool]
    has_generated_files: Callable[[], bool]
    has_file_content_fallback: Callable[[], bool]
    set_status: Callable[[str], None]
    on_turn: Callable[[int], None] = lambda _turn: None
    model_name: str = ""
    max_turns: int = 0


async def run_agent_runtime_loop(
    ctx: AgentRuntimeLoopContext,
) -> AgentRuntimeLoopResult:
    """Run model turns until a callback explicitly returns a terminal result.

    The callbacks return (continue_loop, reply, data). A continuation must have
    persisted any required checkpoint before returning. No tool is executed here
    unless the caller's execute_tool_call policy callback authorizes it.
    """
    turn = 0
    while True:
        if ctx.max_turns > 0 and turn >= ctx.max_turns:
            return AgentRuntimeLoopResult(
                "🟡 **Tarefa pausada:** o limite de turnos do worker foi atingido. O checkpoint foi preservado para retomada.",
                {"model": ctx.model_name, "budget_exhausted": True},
            )
        if await ctx.stop_requested():
            return AgentRuntimeLoopResult(
                "🛑 **Tarefa cancelada.** A execução foi interrompida entre etapas; nenhuma nova ferramenta será iniciada.",
                {"model": ctx.model_name, "cancelled": True},
            )

        turn += 1
        ctx.on_turn(turn)
        file_content_only = (
            ctx.has_file_content_fallback()
            and not ctx.has_generated_files()
            and (
                ctx.is_file_creation_request(ctx.task)
                or ctx.is_document_download_request(ctx.task)
            )
        )
        ctx.set_status("Pesquisando…" if turn == 1 else "Processando…")
        result: AgentTurnResult = await request_agent_turn(
            ctx.request_turn,
            ctx.messages,
            use_tools=not file_content_only,
            parse_tool_call=ctx.parse_tool_call,
        )

        if await ctx.stop_requested():
            return AgentRuntimeLoopResult(
                "🛑 **Tarefa cancelada.** A execução foi interrompida entre etapas; nenhuma nova ferramenta será iniciada.",
                {"model": ctx.model_name, "cancelled": True},
            )

        call = result.tool_call
        if call and call[0] == "create_file" and not (
            ctx.is_file_creation_request(ctx.task)
            or ctx.is_document_download_request(ctx.task)
        ):
            call = None

        if not call:
            should_continue, reply, data = await ctx.resolve_no_tool_call(result)
        else:
            name, arguments = call
            should_continue, reply, data = await ctx.execute_tool_call(
                name, arguments, result.content, result.data
            )

        if should_continue:
            continue
        return AgentRuntimeLoopResult(reply, data)
