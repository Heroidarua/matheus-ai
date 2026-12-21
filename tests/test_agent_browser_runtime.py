from __future__ import annotations

import pytest

from app.agent_browser_runtime import (
    AgentBrowserRuntimeContext,
    prepare_required_browser_execution,
)


def make_context(*, required=("open", "inspect"), resume=False, plan=None, action=None, stop=None, persist=None):
    calls = []
    events = []
    messages = []
    completed = set()
    step_count = [0]
    async def default_action(session, **kwargs):
        calls.append((session, kwargs))
        name = kwargs.get("action")
        if name == "open":
            return {"ok": True, "url": "https://example.com", "title": "Example"}
        if name == "inspect":
            return {"ok": True, "url": "https://example.com", "elements": [{"tag": "button"}]}
        if name == "scroll":
            return {
                "ok": True, "url": "https://example.com", "requested_delta_y": 400,
                "scroll_y_before": 0, "scroll_y_after": 400, "actual_delta_y": 400,
                "scrolled": True, "visible_text": "content",
            }
        return {"ok": True}
    async def no_cancel():
        return False
    ctx = AgentBrowserRuntimeContext(
        task="open example.com", session_id="session-1", active_model_name="test-model",
        required_steps=required, resume=resume,
        get_step_count=lambda: step_count[0],
        increment_step_count=lambda: step_count.__setitem__(0, step_count[0] + 1),
        completed_steps=completed,
        events=events, messages=messages, loop_status={}, browser_session_id="browser-1",
        browser_task_plan=plan or (lambda _task: ("https://example.com", None)),
        browser_action=action or default_action, stop_if_cancelled=stop or no_cancel,
        persist_checkpoint=persist,
    )
    return ctx, calls, events, messages, completed


@pytest.mark.asyncio
async def test_required_browser_sequence_records_verified_evidence():
    ctx, calls, events, messages, completed = make_context(
        required=("open", "inspect", "scroll"),
        plan=lambda _task: ("https://example.com", 400),
    )
    result = await prepare_required_browser_execution(ctx)
    assert result is None
    assert [kwargs["action"] for _, kwargs in calls] == ["open", "inspect", "scroll", "inspect"]
    assert {session for session, _ in calls} == {"browser-1"}
    assert [event["action"] for event in events] == ["open", "inspect", "scroll", "inspect"]
    assert completed == {"open", "inspect", "scroll"}
    assert len(messages) == 2
    assert "Evidências verificadas" in messages[1]["content"]
    assert events[2]["browser_evidence"]["actual_delta_y"] == 400


@pytest.mark.asyncio
async def test_browser_failure_returns_error_without_claiming_success():
    async def fail_open(_session, **_kwargs):
        return {"ok": False, "error": "Chromium indisponível"}
    ctx, _calls, events, _messages, _completed = make_context(action=fail_open)
    result = await prepare_required_browser_execution(ctx)
    assert result is not None
    assert "Chromium indisponível" in result.reply
    assert result.data["browser_error"] == "Chromium indisponível"
    assert events[0]["ok"] is False


@pytest.mark.asyncio
async def test_resume_does_not_repeat_mandatory_browser_actions():
    ctx, calls, _events, _messages, _completed = make_context(resume=True)
    result = await prepare_required_browser_execution(ctx)
    assert result is None
    assert calls == []


@pytest.mark.asyncio
async def test_blank_tab_request_is_deterministic_and_returns():
    ctx, calls, _events, _messages, _completed = make_context(required=("new_tab",))
    result = await prepare_required_browser_execution(ctx)
    assert result is not None
    assert result.data["browser"] == "blank_tab_opened"
    assert calls[0][1]["action"] == "new_tab"


@pytest.mark.asyncio
async def test_cancel_before_browser_action_stops_execution():
    async def cancelled():
        return True
    ctx, calls, _events, _messages, _completed = make_context(stop=cancelled)
    result = await prepare_required_browser_execution(ctx)
    assert result is not None and result.data["cancelled"] is True
    assert calls == []


@pytest.mark.asyncio
async def test_browser_evidence_is_checkpointed_after_each_action_result():
    persisted = []

    async def persist(result, confirmed):
        persisted.append({**dict(result), "confirmed": confirmed})

    ctx, _calls, events, _messages, _completed = make_context(
        required=("open", "inspect"),
        persist=persist,
    )
    result = await prepare_required_browser_execution(ctx)

    assert result is None
    assert len(persisted) == 2
    assert len(events) == 2
    assert all(item["ok"] and item["confirmed"] for item in persisted)


@pytest.mark.asyncio
async def test_browser_action_with_missing_evidence_is_not_checkpointed_as_confirmed():
    persisted = []

    async def incomplete_open(_session, **_kwargs):
        return {"ok": True, "title": "No URL returned"}

    async def persist(result, confirmed):
        persisted.append((dict(result), confirmed))

    ctx, _calls, _events, _messages, _completed = make_context(
        action=incomplete_open,
        persist=persist,
    )
    result = await prepare_required_browser_execution(ctx)

    assert result is not None
    assert result.data["browser_error"]
    assert len(persisted) == 1
    assert persisted[0][1] is False
