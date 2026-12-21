"""Transport-neutral model turn execution shared by chat and worker adapters."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Awaitable, Callable

from app.agent_runtime import normalize_model_message_for_tools

ModelRequest = Callable[[list[dict[str, Any]], bool], Awaitable[Any]]
ToolCallParser = Callable[[str], tuple[str, dict[str, Any]] | None]


@dataclass(frozen=True)
class AgentTurnResult:
    data: dict[str, Any]
    content: str
    tool_call: tuple[str, dict[str, Any]] | None


async def request_agent_turn(
    request_model: ModelRequest,
    messages: list[dict[str, Any]],
    *,
    use_tools: bool,
    parse_tool_call: ToolCallParser,
) -> AgentTurnResult:
    """Request one model turn and normalize its optional allow-listed tool call.

    The caller owns provider configuration, HTTP client lifetime and timeout.
    This function owns response validation and the shared model-message contract.
    """
    response = await request_model(messages, use_tools)
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict):
        raise ValueError("O provedor retornou uma resposta inválida.")
    choices = data.get("choices") or []
    if not choices:
        raise ValueError("O modelo não retornou escolhas")
    message = choices[0].get("message") or {}
    content = normalize_model_message_for_tools(message)
    tool_call = parse_tool_call(content) if use_tools else None
    return AgentTurnResult(data=data, content=content, tool_call=tool_call)
