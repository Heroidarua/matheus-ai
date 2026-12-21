import pytest

from app.agent_job_controller import AgentJobController


@pytest.mark.asyncio
async def test_persist_status_builds_checkpoint_and_uses_injected_writer():
    writes = []
    controller = AgentJobController(
        job_id="job-1",
        checkpoint=lambda status: {"status": status, "step_count": 3},
        persist=_record_write(writes),
        cancellation_requested=_return_false(),
        finalize_cancellation=_record_finalize([]),
        on_cancelled=_record_notification([]),
    )

    await controller.persist_status("running")

    assert writes == [("running", {"status": "running", "step_count": 3})]


@pytest.mark.asyncio
async def test_cancel_finalizes_checkpoint_and_notifies_without_persisting_running():
    finalized = []
    notifications = []
    writes = []
    controller = AgentJobController(
        job_id="job-2",
        checkpoint=lambda status: {"status": status, "pending_tool": None},
        persist=_record_write(writes),
        cancellation_requested=_return_true(),
        finalize_cancellation=_record_finalize(finalized),
        on_cancelled=_record_notification(notifications),
    )

    assert await controller.stop_if_cancelled() is True
    assert finalized == [{"status": "cancelled", "pending_tool": None}]
    assert notifications == [True]
    assert writes == []


@pytest.mark.asyncio
async def test_no_job_never_queries_cancellation():
    async def unexpected_query():
        pytest.fail("cancellation lookup must not run without a job")

    controller = AgentJobController(
        job_id=None,
        checkpoint=lambda status: {},
        persist=_record_write([]),
        cancellation_requested=unexpected_query,
        finalize_cancellation=_record_finalize([]),
        on_cancelled=_record_notification([]),
    )

    assert await controller.stop_if_cancelled() is False
    await controller.persist_status("running")


def _record_write(target):
    async def write(status, state):
        target.append((status, state))
    return write


def _record_finalize(target):
    async def finalize(state):
        target.append(state)
    return finalize


def _record_notification(target):
    async def notify():
        target.append(True)
    return notify


def _return_false():
    async def read():
        return False
    return read


def _return_true():
    async def read():
        return True
    return read
