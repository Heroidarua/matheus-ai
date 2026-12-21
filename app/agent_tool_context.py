"""Explicit dependency contract for ADA-M agent tool handlers.

This context intentionally contains execution capabilities, not FastAPI Request,
SSE response objects, cookies, or model/provider secrets. HTTP and worker
adapters are responsible for constructing the same contract from their own
authorized runtime resources.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable


@dataclass(slots=True)
class AgentToolContext:
    """Dependencies required by the concrete agent tool handlers."""

    asyncio: Any
    HTTPException: type[Exception]
    session_id: str
    job_task: str
    loop_status: dict[str, str]
    generate_image_for_agent: Callable[..., Any]
    publish_generated_image: Callable[..., Any]
    events: list[dict[str, Any]]
    get_step_count: Callable[[], int]
    tool_web_search: Callable[..., Any]
    sources: list[dict[str, Any]]
    extract_spiderfoot_target: Callable[..., Any]
    is_authorized_spiderfoot_request: Callable[..., Any]
    run_spiderfoot_scan: Callable[..., Any]
    calcular_seguro: Callable[..., Any]
    tool_browser_action: Callable[..., Any]
    browser_session_id: str
    required_browser_steps: tuple[str, ...]
    completed_browser_steps: set[str]
    tool_web_fetch: Callable[..., Any]
    create_generated_file: Callable[..., Any]
    generated_files: list[dict[str, Any]]
    publish_generated_file: Callable[..., Any]
    is_terminal_tool_call_authorized: Callable[..., Any]
    terminal_required: bool
    increment_terminal_calls: Callable[[], None]
    terminal_calls_this_run: int
    publish_terminal_preview: Callable[..., Any]
    redact_terminal_preview: Callable[..., str]
    run_terminal_command: Callable[..., Any]
    terminal_session: Any
    forward_terminal_event: Callable[..., Any]
    terminal_calls_total: int
    fetched_urls: set[str]
    web_max_fetches: int
