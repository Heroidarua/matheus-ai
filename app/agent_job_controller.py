"""Job lifecycle coordination shared by chat and autonomous execution.

The controller owns no database connection or HTTP transport. Adapters inject
persistence, cancellation lookup/finalization, checkpoint creation and events.
"""
from __future__ import annotations

from typing import Any, Awaitable, Callable


CheckpointFactory = Callable[[str], dict[str, Any]]
AsyncStatusWriter = Callable[[str, dict[str, Any]], Awaitable[None]]
AsyncStateReader = Callable[[], Awaitable[bool]]
AsyncStateFinalizer = Callable[[dict[str, Any]], Awaitable[None]]
AsyncNotification = Callable[[], Awaitable[None]]


class AgentJobController:
    """Coordinate checkpoints and cooperative cancellation for one job."""

    def __init__(
        self,
        *,
        job_id: str | None,
        checkpoint: CheckpointFactory,
        persist: AsyncStatusWriter,
        cancellation_requested: AsyncStateReader,
        finalize_cancellation: AsyncStateFinalizer,
        on_cancelled: AsyncNotification,
    ) -> None:
        self.job_id = job_id
        self._checkpoint = checkpoint
        self._persist = persist
        self._cancellation_requested = cancellation_requested
        self._finalize_cancellation = finalize_cancellation
        self._on_cancelled = on_cancelled

    async def persist_status(self, status: str) -> None:
        if not self.job_id:
            return
        state = self._checkpoint(status)
        await self._persist(status, state)

    async def stop_if_cancelled(self) -> bool:
        if not self.job_id:
            return False
        if not await self._cancellation_requested():
            return False
        state = self._checkpoint("cancelled")
        await self._finalize_cancellation(state)
        await self._on_cancelled()
        return True
