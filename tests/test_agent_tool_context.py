from dataclasses import fields

from app.agent_tool_context import AgentToolContext


def test_agent_tool_context_is_an_explicit_runtime_contract():
    names = {field.name for field in fields(AgentToolContext)}

    assert {
        "session_id",
        "job_task",
        "image_error_type",
        "loop_status",
        "tool_web_search",
        "tool_browser_action",
        "create_generated_file",
        "run_terminal_command",
        "get_terminal_calls_this_run",
        "get_terminal_calls_total",
        "fetched_urls",
        "emit_event",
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
        "HTTPException",
    })


def test_tool_context_exposes_transport_neutral_event_sinks():
    names = {field.name for field in fields(AgentToolContext)}

    assert {"emit_event", "emit_file", "emit_image"} <= names
    assert not names.intersection({
        "publish_terminal_preview",
        "publish_generated_file",
        "publish_generated_image",
        "sse_queue",
    })
