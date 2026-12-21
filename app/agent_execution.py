"""Serializable execution state shared by inline chat and the autonomous worker.

This module contains only deterministic state restoration/checkpoint logic.
It deliberately has no HTTP, SSE, database, model-client, or VPS dependencies.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class AgentExecutionState:
    job_id: str | None
    task: str
    terminal_calls_total: int = 0
    step_count: int = 0
    events: list[dict[str, Any]] = field(default_factory=list)
    generated_files: list[dict[str, Any]] = field(default_factory=list)
    pending_tool: dict[str, Any] | None = None
    required_browser_steps: tuple[str, ...] = ()
    completed_browser_steps: set[str] = field(default_factory=set)
    browser_recovery_attempts: int = 0
    terminal_calls_this_run: int = 0
    pause_reason: str = ""
    budget_exhausted: bool = False
    saved_state: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def restore(
        cls,
        *,
        job_id: str | None,
        task: str,
        saved_state: dict[str, Any] | None,
        resume: bool,
        required_browser_steps: tuple[str, ...] | list[str] = (),
    ) -> "AgentExecutionState":
        saved = saved_state if isinstance(saved_state, dict) else {}
        events = list(saved.get("events") or [])
        completed = {
            str(event.get("action"))
            for event in events
            if isinstance(event, dict)
            and event.get("tool") == "browser"
            and event.get("ok")
            and event.get("action")
        }
        return cls(
            job_id=job_id,
            task=task,
            terminal_calls_total=int(saved.get("terminal_calls_total", 0)),
            step_count=int(saved.get("step_count", 0)),
            events=events,
            generated_files=list(saved.get("generated_files") or []) if resume else [],
            pending_tool=saved.get("pending_tool"),
            required_browser_steps=tuple(required_browser_steps),
            completed_browser_steps=completed,
            saved_state=saved,
        )

    def recover_uncertain_tool(
        self, messages: list[dict[str, Any]]
    ) -> dict[str, Any] | None:
        """Record an interrupted side effect without replaying it automatically."""
        if not self.pending_tool:
            return None
        pending = self.pending_tool
        messages.append({
            "role": "user",
            "content": (
                "A execução anterior foi interrompida depois de registrar uma ferramenta como iniciada, "
                "mas antes de salvar seu resultado. O resultado é incerto. NÃO repita essa ação automaticamente. "
                "Primeiro verifique o estado atual de forma somente leitura e só então decida o próximo passo."
            ),
        })
        self.events.append({
            "step": self.step_count,
            "tool": pending.get("name", "unknown"),
            "command": (pending.get("args") or {}).get("command", ""),
            "ok": False,
            "uncertain": True,
            "note": "Processo interrompido; ação não repetida automaticamente.",
        })
        self.pending_tool = None
        return pending

    def checkpoint(
        self,
        *,
        messages: list[dict[str, Any]],
        sources: list[dict[str, Any]],
        fetched_urls: set[str] | list[str],
        pause_reason: str | None = None,
        cancel_requested: bool = False,
    ) -> dict[str, Any]:
        state = {
            "messages": messages,
            "sources": sources,
            "fetched_urls": sorted(fetched_urls),
            "terminal_calls_total": self.terminal_calls_total,
            "step_count": self.step_count,
            "events": self.events[-80:],
            "generated_files": self.generated_files[-30:],
            "pending_tool": self.pending_tool,
            "pause_reason": self.pause_reason if pause_reason is None else pause_reason,
        }
        state["cancel_requested"] = bool(
            self.saved_state.get("cancel_requested")
        ) or cancel_requested
        return state
