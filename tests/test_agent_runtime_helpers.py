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
