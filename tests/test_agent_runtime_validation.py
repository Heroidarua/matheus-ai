def test_validate_agent_tool_call_normalizes_browser_and_bounds_arguments():
    from app.agent_runtime import validate_agent_tool_call

    result = validate_agent_tool_call(
        '{"tool":"browser","args":{"action":"scroll","delta_y":9000}}',
        normalize_spiderfoot_target=lambda value: str(value),
    )
    assert result is None

    result = validate_agent_tool_call(
        '{"tool":"browser","args":{"action":"scroll","delta_y":-1200}}',
        normalize_spiderfoot_target=lambda value: str(value),
    )
    assert result == ("browser", {"action": "scroll", "delta_y": -1200})


def test_validate_agent_tool_call_requires_explicit_file_name_and_content():
    from app.agent_runtime import validate_agent_tool_call

    result = validate_agent_tool_call(
        '{"tool":"create_file","args":{"name":"x.txt","content":"ok"}}',
        normalize_spiderfoot_target=lambda value: str(value),
    )
    assert result == ("create_file", {"name": "x.txt", "content": "ok"})

    assert validate_agent_tool_call(
        '{"tool":"create_file","args":{"name":"x.txt","content":" "}}',
        normalize_spiderfoot_target=lambda value: str(value),
    ) is None
