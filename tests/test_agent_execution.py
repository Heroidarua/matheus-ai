from app.agent_execution import AgentExecutionState


def test_restore_execution_state_preserves_checkpoint_and_browser_progress():
    state = AgentExecutionState.restore(
        job_id="job-1",
        task="Abra o site e faça uma busca",
        saved_state={
            "terminal_calls_total": 3,
            "step_count": 5,
            "events": [
                {"tool": "browser", "action": "new_tab", "ok": True},
                {"tool": "browser", "action": "navigate", "ok": False},
            ],
            "generated_files": [{"id": "file-1"}],
            "pending_tool": None,
        },
        resume=True,
        required_browser_steps=("new_tab", "navigate"),
    )

    assert state.job_id == "job-1"
    assert state.terminal_calls_total == 3
    assert state.step_count == 5
    assert state.completed_browser_steps == {"new_tab"}
    assert state.generated_files == [{"id": "file-1"}]


def test_interrupted_tool_is_recorded_as_uncertain_and_never_replayed():
    state = AgentExecutionState.restore(
        job_id="job-2",
        task="Execute uma ação",
        saved_state={
            "step_count": 7,
            "events": [],
            "pending_tool": {
                "name": "terminal",
                "args": {"command": "touch /tmp/side-effect"},
            },
        },
        resume=True,
    )
    messages = []

    pending = state.recover_uncertain_tool(messages)

    assert pending["name"] == "terminal"
    assert state.pending_tool is None
    assert messages[-1]["role"] == "user"
    assert "NÃO repita" in messages[-1]["content"]
    assert state.events[-1]["uncertain"] is True
    assert state.events[-1]["command"] == "touch /tmp/side-effect"


def test_checkpoint_keeps_bounded_history_and_cancel_signal():
    state = AgentExecutionState.restore(
        job_id="job-3",
        task="Tarefa",
        saved_state={"cancel_requested": True, "events": [{} for _ in range(90)]},
        resume=True,
    )
    checkpoint = state.checkpoint(
        messages=[{"role": "user", "content": "continue"}],
        sources=[],
        fetched_urls={"https://example.com", "https://example.org"},
    )

    assert len(checkpoint["events"]) == 80
    assert checkpoint["cancel_requested"] is True
    assert checkpoint["fetched_urls"] == [
        "https://example.com",
        "https://example.org",
    ]


def test_new_execution_does_not_restore_old_generated_files():
    state = AgentExecutionState.restore(
        job_id=None,
        task="Nova tarefa",
        saved_state={"generated_files": [{"id": "old"}]},
        resume=False,
    )

    assert state.generated_files == []
