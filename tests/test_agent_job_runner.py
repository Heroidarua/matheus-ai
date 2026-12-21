from __future__ import annotations

import pytest

from app.agent_job_runner import build_agent_job_runner


@pytest.mark.asyncio
async def test_background_runner_pauses_uncertain_tool_without_replaying_it():
    runner = build_agent_job_runner()
    checkpoint_calls = []

    async def checkpoint(state):
        checkpoint_calls.append(state)

    async def cancellation_requested():
        return False

    async def shutdown_requested():
        return False

    result = await runner(
        {
            "id": "job-uncertain",
            "owner_id": "owner-uncertain",
            "task": "Execute uma ação",
            "state": {
                "pending_tool": {"name": "terminal", "args": {"command": "echo unsafe-to-repeat"}},
                "messages": [{"role": "user", "content": "Execute uma ação"}],
            },
        },
        checkpoint,
        cancellation_requested,
        shutdown_requested,
    )

    assert result.status == "paused"
    assert result.state["pending_tool"]["name"] == "terminal"
    assert checkpoint_calls == []


@pytest.mark.asyncio
async def test_background_runner_rejects_job_without_stable_owner_or_id():
    runner = build_agent_job_runner()

    async def unused(*_args):
        raise AssertionError("callbacks must not be invoked")

    with pytest.raises(ValueError, match="owner_id"):
        await runner(
            {"id": "job-invalid", "owner_id": "", "task": "Task", "state": {}},
            unused,
            unused,
            unused,
        )
