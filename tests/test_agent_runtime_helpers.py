from app.agent_runtime_helpers import (
    FILE_TOOL_INSTRUCTION,
    build_terminal_output_event,
    format_terminal_reply,
)


def test_file_tool_instruction_requires_confirmed_creation_and_no_extra_files():
    assert "Não diga que criou antes de receber ok=true" in FILE_TOOL_INSTRUCTION
    assert "Não crie arquivos de exemplo ou arquivos extras" in FILE_TOOL_INSTRUCTION


def test_terminal_output_event_redacts_and_normalizes_executor_output():
    seen = []
    event = build_terminal_output_event(
        {"event": "output", "stream": "stderr", "text": "token=secret"},
        lambda value: seen.append(value) or "[redacted]",
    )
    assert seen == ["token=secret"]
    assert event == {"phase": "output", "stream": "stderr", "text": "[redacted]"}


def test_terminal_output_event_ignores_non_output_events():
    assert build_terminal_output_event({"event": "completed"}, str) is None


def test_terminal_reply_reports_unconfirmed_background_start():
    reply = format_terminal_reply({
        "status": "started",
        "completion_confirmed": False,
        "message": "Pedido aceito",
    })
    assert "iniciada na VPS" in reply
    assert "NÃO foi verificada" in reply


def test_terminal_reply_reports_exit_code_and_workspace():
    reply = format_terminal_reply({
        "stdout": "ok",
        "stderr": "warning",
        "exit_code": 2,
        "workspace": "/workspace",
    })
    assert "terminou com erro" in reply
    assert "ok" in reply
    assert "[stderr]" in reply
    assert "Código de saída: 2" in reply
    assert "Workspace: /workspace" in reply


def test_terminal_reply_does_not_claim_success_on_error():
    reply = format_terminal_reply({"error": "executor indisponível"})
    assert "não conseguiu executar" in reply
    assert "executor indisponível" in reply


def test_build_tool_execution_event_preserves_browser_evidence():
    from app.agent_runtime_helpers import build_tool_execution_event

    event = build_tool_execution_event(
        "browser",
        {"action": "scroll"},
        {
            "ok": True,
            "url": "https://example.com",
            "title": "Example",
            "requested_delta_y": 500,
            "scroll_y_before": 0,
            "scroll_y_after": 480,
            "actual_delta_y": 480,
            "visible_text": "content",
            "elements": [{"tag": "button"}] * 15,
        },
        3,
    )

    assert event["step"] == 3
    assert event["action"] == "scroll"
    assert event["ok"] is True
    assert event["browser_evidence"]["actual_delta_y"] == 480
    assert len(event["browser_evidence"]["elements"]) == 12


def test_build_tool_execution_event_handles_non_mapping_tool_results():
    from app.agent_runtime_helpers import build_tool_execution_event

    event = build_tool_execution_event("calculate", {}, "42", 1)

    assert event["ok"] is True
    assert event["exit_code"] is None
    assert event["browser_evidence"] is None
