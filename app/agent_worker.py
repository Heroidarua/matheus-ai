"""Independent PostgreSQL-backed worker lifecycle for ADA-M agent jobs.

The worker owns queue claiming, lease renewal, checkpoints and shutdown. The
actual ADA-M execution runtime is injected and must not depend on FastAPI,
Request, cookies, or SSE. This module intentionally does not provide a fake
runner or mark jobs complete without a runner result.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import uuid
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Mapping

from app.agent_jobs import (
    claim_next_job,
    heartbeat_job,
    is_job_cancellation_requested,
    recover_expired_jobs,
    save_worker_checkpoint,
)

logger = logging.getLogger(__name__)

Runner = Callable[..., Any]
_ALLOWED_FINAL_STATUSES = {"paused", "completed", "budget_exhausted", "failed", "cancelled"}


class WorkerLeaseLost(RuntimeError):
    """Raised when this worker no longer owns the job's active lease."""


@dataclass(frozen=True)
class AgentWorkerResult:
    status: str
    state: dict[str, Any]
    task: str | None = None

    def __post_init__(self) -> None:
        if self.status not in _ALLOWED_FINAL_STATUSES:
            raise ValueError("Resultado final do worker possui status inválido.")
        if not isinstance(self.state, dict):
            raise TypeError("O estado final do worker deve ser um objeto.")


class AgentWorker:
    """Poll and execute durable jobs with a renewable PostgreSQL lease.

    runner(job, checkpoint, cancellation_requested, shutdown_requested) must be
    an independent ADA-M runtime. checkpoint(state) persists progress under the
    current lease. The runner returns AgentWorkerResult; completion is never inferred.
    """

    def __init__(
        self,
        runner: Runner,
        *,
        worker_id: str | None = None,
        lease_seconds: int = 90,
        heartbeat_interval: float = 20.0,
        poll_interval: float = 2.0,
    ) -> None:
        if not callable(runner):
            raise TypeError("Um runtime runner independente é obrigatório.")
        if heartbeat_interval <= 0 or poll_interval <= 0:
            raise ValueError("Os intervalos do worker devem ser positivos.")
        self.runner = runner
        self.worker_id = str(worker_id or ("ada-worker-" + uuid.uuid4().hex))[:128]
        self.lease_seconds = min(max(int(lease_seconds), 15), 600)
        self.heartbeat_interval = float(heartbeat_interval)
        self.poll_interval = float(poll_interval)
        self._stop_event: asyncio.Event | None = None

    async def _heartbeat_loop(
        self, job_id: str, lease_lost: asyncio.Event
    ) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_interval)
            try:
                renewed = await asyncio.to_thread(
                    heartbeat_job, job_id, self.worker_id, self.lease_seconds
                )
            except Exception:
                logger.exception("Worker heartbeat failed for job %s", job_id)
                lease_lost.set()
                return
            if not renewed:
                lease_lost.set()
                logger.warning("Worker lease lost for job %s", job_id)
                return

    async def run_once(self) -> bool:
        """Claim and run one job. Return False when the queue is empty."""
        job = await asyncio.to_thread(
            claim_next_job, self.worker_id, self.lease_seconds
        )
        if not job:
            return False

        job_id = str(job["id"])
        owner_id = str(job["owner_id"])
        task = str(job["task"])
        lease_lost = asyncio.Event()
        latest_checkpoint = dict(job.get("state") or {})
        heartbeat_task = asyncio.create_task(
            self._heartbeat_loop(job_id, lease_lost)
        )

        async def checkpoint(
            state: Mapping[str, Any], status: str = "running"
        ) -> None:
            if lease_lost.is_set():
                raise WorkerLeaseLost("O worker perdeu o lease desta tarefa.")
            if status != "running":
                raise ValueError("Somente o worker pode finalizar ou pausar uma tarefa; checkpoints intermediários devem permanecer running.")
            if not isinstance(state, Mapping):
                raise TypeError("Checkpoint deve ser um objeto.")
            latest_checkpoint.clear()
            latest_checkpoint.update(dict(state))
            saved = await asyncio.to_thread(
                save_worker_checkpoint,
                owner_id,
                job_id,
                self.worker_id,
                task,
                status,
                dict(state),
            )
            if not saved:
                lease_lost.set()
                raise WorkerLeaseLost("O PostgreSQL recusou o checkpoint: lease não pertence mais a este worker.")

        async def cancellation_requested() -> bool:
            if lease_lost.is_set():
                return True
            return await asyncio.to_thread(
                is_job_cancellation_requested, owner_id, job_id
            )

        async def shutdown_requested() -> bool:
            return bool(self._stop_event and self._stop_event.is_set())

        try:
            result = self.runner(
                job, checkpoint, cancellation_requested, shutdown_requested
            )
            if inspect.isawaitable(result):
                result = await result
            if lease_lost.is_set():
                raise WorkerLeaseLost("O lease expirou durante a execução.")
            if not isinstance(result, AgentWorkerResult):
                raise TypeError(
                    "O runtime deve retornar AgentWorkerResult com status e checkpoint explícitos."
                )
            final_state = dict(result.state)
            final_status = result.status
            if await cancellation_requested():
                final_status = "cancelled"
                final_state["cancel_requested"] = True
            elif await shutdown_requested():
                final_status = "paused"
                final_state["pause_reason"] = (
                    "Worker encerrado para manutenção; checkpoint preservado."
                )
            saved = await asyncio.to_thread(
                save_worker_checkpoint,
                owner_id,
                job_id,
                self.worker_id,
                result.task or task,
                final_status,
                final_state,
            )
            if not saved:
                lease_lost.set()
                raise WorkerLeaseLost("Não foi possível finalizar: o lease não pertence mais a este worker.")
            logger.info("Agent job %s finished with status %s", job_id, result.status)
        except WorkerLeaseLost:
            logger.warning("Job %s stopped because its lease was lost", job_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.exception("Agent runtime failed for job %s", job_id)
            if not lease_lost.is_set():
                failure_state = dict(latest_checkpoint)
                failure_state["worker_error"] = type(exc).__name__
                try:
                    await asyncio.to_thread(
                        save_worker_checkpoint,
                        owner_id,
                        job_id,
                        self.worker_id,
                        task,
                        "failed",
                        failure_state,
                    )
                except Exception:
                    logger.exception("Could not persist failed status for job %s", job_id)
        finally:
            heartbeat_task.cancel()
            try:
                await heartbeat_task
            except asyncio.CancelledError:
                pass
        return True

    async def serve(self, stop_event: asyncio.Event) -> None:
        """Recover abandoned leases once, then poll until graceful shutdown."""
        self._stop_event = stop_event
        recovered = await asyncio.to_thread(recover_expired_jobs)
        logger.info("Agent worker recovery: %s", recovered)
        while not stop_event.is_set():
            did_work = await self.run_once()
            if did_work:
                continue
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self.poll_interval)
            except asyncio.TimeoutError:
                continue
