"""Dependency-injected executor for ADA-M agent tools.

The executor owns tool lookup and invocation only. Concrete integrations (HTTP,
SSE, browser, terminal, storage, and model clients) are supplied by the caller.
"""
from __future__ import annotations

import inspect
from collections.abc import Callable, Mapping
from typing import Any


class AgentToolExecutor:
    """Execute an allow-listed tool through an injected handler registry."""

    def __init__(self, handlers: Mapping[str, Callable[..., Any]]) -> None:
        if not isinstance(handlers, Mapping):
            raise TypeError("handlers must be a mapping")
        normalized: dict[str, Callable[..., Any]] = {}
        for name, handler in handlers.items():
            if not isinstance(name, str) or not name.strip():
                raise ValueError("tool names must be non-empty strings")
            if not callable(handler):
                raise TypeError(f"handler for {name!r} must be callable")
            normalized[name] = handler
        self._handlers = normalized

    @property
    def tool_names(self) -> frozenset[str]:
        """Return the immutable set of registered tool names."""
        return frozenset(self._handlers)

    async def execute(self, name: str, arguments: Mapping[str, Any]) -> Any:
        """Invoke one registered handler and await it when necessary."""
        if not isinstance(name, str) or name not in self._handlers:
            raise ValueError(f"Unknown or unavailable agent tool: {name!r}")
        if not isinstance(arguments, Mapping):
            raise TypeError("tool arguments must be a mapping")
        handler = self._handlers[name]
        result = handler(**dict(arguments))
        if inspect.isawaitable(result):
            return await result
        return result
