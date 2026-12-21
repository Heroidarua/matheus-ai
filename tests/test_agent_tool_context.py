from dataclasses import fields

from app.agent_tool_context import AgentToolContext


def test_agent_tool_context_is_an_explicit_runtime_contract():
    names = {field.name for field in fields(AgentToolContext)}

    assert {
        "session_id",
        "job_task",
        "loop_status",
        "tool_web_search",
        "tool_browser_action",
        "create_generated_file",
        "run_terminal_command",
        "fetched_urls",
        "publish_terminal_preview",
    } <= names


def test_agent_tool_context_does_not_capture_http_transport_or_secrets():
    names = {field.name for field in fields(AgentToolContext)}

    assert not names.intersection({
        "request",
        "response",
        "streaming_response",
        "cookie",
        "authorization_header",
        "api_key",
        "provider_secret",
    })
