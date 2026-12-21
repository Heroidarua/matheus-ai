import asyncio

import app.agent_worker as worker_module
from app.agent_worker import AgentWorker, AgentWorkerResult


def test_worker_executes_runner_and_persists_explicit_final_result(monkeypatch):
    job = {
        "id": "job-1",
        "owner_id": "owner-1",
        "task": "Faça uma tarefa",
        "state": {"step_count": 1},
    }
    saved = []

    monkeypatch.setattr(worker_module, "claim_next_job", lambda *_: job)
    monkeypatch.setattr(worker_module, "heartbeat_job", lambda *_: True)
    monkeypatch.setattr(worker_module, "is_job_cancellation_requested", lambda *_: False)
    monkeypatch.setattr(
        worker_module,
        "save_worker_checkpoint",
        lambda *args: saved.append(args) or True,
    )

    async def runner(claimed, checkpoint, cancellation_requested, shutdown_requested):
        assert claimed["id"] == "job-1"
        assert await cancellation_requested() is False
        assert await shutdown_requested() is False
        await checkpoint({"step_count": 2, "events": []})
        return AgentWorkerResult("completed", {"step_count": 3})

    worker = AgentWorker(runner, worker_id="worker-test", heartbeat_interval=3600)
    assert asyncio.run(worker.run_once()) is True

    assert len(saved) == 2
    assert saved[0][4] == "running"
    assert saved[0][5]["step_count"] == 2
    assert saved[1][4] == "completed"
    assert saved[1][5]["step_count"] == 3


def test_worker_does_not_infer_completion_when_runner_returns_no_result(monkeypatch):
    job = {
        "id": "job-2",
        "owner_id": "owner-2",
        "task": "Tarefa sem resultado",
        "state": {},
    }
    saved = []

    monkeypatch.setattr(worker_module, "claim_next_job", lambda *_: job)
    monkeypatch.setattr(worker_module, "heartbeat_job", lambda *_: True)
    monkeypatch.setattr(
        worker_module,
        "save_worker_checkpoint",
        lambda *args: saved.append(args) or True,
    )

    async def runner(*_args):
        return None

    worker = AgentWorker(runner, worker_id="worker-test", heartbeat_interval=3600)
    assert asyncio.run(worker.run_once()) is True

    assert len(saved) == 1
    assert saved[0][4] == "failed"
    assert saved[0][5]["worker_error"] == "TypeError"


def test_worker_returns_false_when_queue_is_empty(monkeypatch):
    monkeypatch.setattr(worker_module, "claim_next_job", lambda *_: None)
    worker = AgentWorker(lambda *_: None, worker_id="worker-test")

    assert asyncio.run(worker.run_once()) is False


def test_worker_failure_preserves_latest_checkpoint(monkeypatch):
    job = {
        "id": "job-3",
        "owner_id": "owner-3",
        "task": "Tarefa com checkpoint",
        "state": {"step_count": 1},
    }
    saved = []

    monkeypatch.setattr(worker_module, "claim_next_job", lambda *_: job)
    monkeypatch.setattr(worker_module, "heartbeat_job", lambda *_: True)
    monkeypatch.setattr(
        worker_module,
        "save_worker_checkpoint",
        lambda *args: saved.append(args) or True,
    )

    async def runner(_job, checkpoint, _cancelled, _shutdown):
        await checkpoint({"step_count": 4, "events": [{"tool": "search", "ok": True}]})
        raise RuntimeError("simulated runtime failure")

    worker = AgentWorker(runner, worker_id="worker-test", heartbeat_interval=3600)
    assert asyncio.run(worker.run_once()) is True

    assert [entry[4] for entry in saved] == ["running", "failed"]
    assert saved[-1][5]["step_count"] == 4
    assert saved[-1][5]["events"][0]["tool"] == "search"
    assert saved[-1][5]["worker_error"] == "RuntimeError"


def test_worker_stops_writing_when_heartbeat_reports_lost_lease(monkeypatch):
    job = {
        "id": "job-4",
        "owner_id": "owner-4",
        "task": "Tarefa com lease perdido",
        "state": {},
    }
    saved = []

    monkeypatch.setattr(worker_module, "claim_next_job", lambda *_: job)
    monkeypatch.setattr(worker_module, "heartbeat_job", lambda *_: False)
    monkeypatch.setattr(
        worker_module,
        "save_worker_checkpoint",
        lambda *args: saved.append(args) or True,
    )

    async def runner(_job, checkpoint, _cancelled, _shutdown):
        await asyncio.sleep(0.02)
        await checkpoint({"step_count": 1})
        return AgentWorkerResult("completed", {"step_count": 1})

    worker = AgentWorker(
        runner, worker_id="worker-test", heartbeat_interval=0.001
    )
    assert asyncio.run(worker.run_once()) is True

    # The worker must not persist a completion after the lease is lost.
    assert saved == []


def test_worker_rejects_nonterminal_final_status():
    try:
        AgentWorkerResult("running", {})
    except ValueError as exc:
        assert "status" in str(exc)
    else:
        raise AssertionError("running is not a valid final result status")


def test_worker_cancellation_wins_race_with_runner_completion(monkeypatch):
    job = {
        "id": "job-cancel-race",
        "owner_id": "owner-cancel-race",
        "task": "Tarefa cancelada no fim",
        "state": {},
    }
    saved = []
    cancellation_checks = iter([True])

    monkeypatch.setattr(worker_module, "claim_next_job", lambda *_: job)
    monkeypatch.setattr(worker_module, "heartbeat_job", lambda *_: True)
    monkeypatch.setattr(
        worker_module,
        "is_job_cancellation_requested",
        lambda *_: next(cancellation_checks, True),
    )
    monkeypatch.setattr(
        worker_module,
        "save_worker_checkpoint",
        lambda *args: saved.append(args) or True,
    )

    async def runner(*_args):
        return AgentWorkerResult("completed", {"step_count": 5})

    worker = AgentWorker(runner, worker_id="worker-test", heartbeat_interval=3600)
    assert asyncio.run(worker.run_once()) is True

    assert saved[-1][4] == "cancelled"
    assert saved[-1][5]["cancel_requested"] is True
    assert saved[-1][5]["step_count"] == 5


def test_worker_pauses_if_shutdown_arrives_before_final_checkpoint(monkeypatch):
    job = {
        "id": "job-shutdown-race",
        "owner_id": "owner-shutdown-race",
        "task": "Tarefa interrompida",
        "state": {"step_count": 2},
    }
    saved = []

    monkeypatch.setattr(worker_module, "claim_next_job", lambda *_: job)
    monkeypatch.setattr(worker_module, "heartbeat_job", lambda *_: True)
    monkeypatch.setattr(worker_module, "is_job_cancellation_requested", lambda *_: False)
    monkeypatch.setattr(
        worker_module,
        "save_worker_checkpoint",
        lambda *args: saved.append(args) or True,
    )

    stop_event = asyncio.Event()

    async def runner(*_args):
        stop_event.set()
        return AgentWorkerResult("completed", {"step_count": 3})

    worker = AgentWorker(runner, worker_id="worker-test", heartbeat_interval=3600)
    worker._stop_event = stop_event

    assert asyncio.run(worker.run_once()) is True
    assert saved[-1][4] == "paused"
    assert saved[-1][5]["step_count"] == 3
    assert "manutenção" in saved[-1][5]["pause_reason"]
