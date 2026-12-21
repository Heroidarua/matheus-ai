"""Standalone ADA-M background worker process."""
from __future__ import annotations

import asyncio
import logging
import os
import signal

from dotenv import load_dotenv

from app.agent_job_runner import build_agent_job_runner
from app.agent_worker import AgentWorker


async def _serve() -> None:
    load_dotenv()
    if not os.getenv("DATABASE_URL", "").strip():
        raise SystemExit(78)

    logging.basicConfig(
        level=os.getenv("ADA_AGENT_WORKER_LOG_LEVEL", "INFO").upper(),
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            signal.signal(sig, lambda *_: stop_event.set())

    worker = AgentWorker(
        build_agent_job_runner(),
        worker_id=os.getenv("ADA_AGENT_WORKER_ID") or None,
        lease_seconds=int(os.getenv("ADA_AGENT_WORKER_LEASE_SECONDS", "90")),
        heartbeat_interval=float(os.getenv("ADA_AGENT_WORKER_HEARTBEAT_SECONDS", "20")),
        poll_interval=float(os.getenv("ADA_AGENT_WORKER_POLL_SECONDS", "2")),
    )
    logging.getLogger(__name__).info("ADA-M background worker starting")
    await worker.serve(stop_event)
    logging.getLogger(__name__).info("ADA-M background worker stopped")


def main() -> None:
    try:
        asyncio.run(_serve())
    except SystemExit:
        raise
    except Exception:
        logging.getLogger(__name__).exception("ADA-M background worker stopped unexpectedly")
        raise


if __name__ == "__main__":
    main()
