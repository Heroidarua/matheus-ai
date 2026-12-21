import pytest

from app.agent_tool_executor import AgentToolExecutor


@pytest.mark.asyncio
async def test_executor_calls_and_awaits_async_handler():
    seen = []

    async def search(query, limit):
        seen.append((query, limit))
        return {"ok": True, "count": 2}

    executor = AgentToolExecutor({"web_search": search})

    result = await executor.execute(
        "web_search", {"query": "ADA-M", "limit": 2}
    )

    assert result == {"ok": True, "count": 2}
    assert seen == [("ADA-M", 2)]


@pytest.mark.asyncio
async def test_executor_supports_sync_handlers():
    executor = AgentToolExecutor({"calculate": lambda expression: expression + 1})

    assert await executor.execute("calculate", {"expression": 41}) == 42


@pytest.mark.asyncio
async def test_executor_rejects_unregistered_tools():
    executor = AgentToolExecutor({"calculate": lambda expression: expression})

    with pytest.raises(ValueError, match="Unknown or unavailable"):
        await executor.execute("terminal", {"command": "id"})


@pytest.mark.asyncio
async def test_executor_requires_mapping_arguments():
    executor = AgentToolExecutor({"calculate": lambda expression: expression})

    with pytest.raises(TypeError, match="arguments must be a mapping"):
        await executor.execute("calculate", ["not", "a", "mapping"])


def test_executor_rejects_invalid_handler_registry():
    with pytest.raises(TypeError, match="must be callable"):
        AgentToolExecutor({"terminal": "not-callable"})


def test_executor_exposes_immutable_registered_tool_names():
    executor = AgentToolExecutor({"terminal": lambda command: command})

    assert executor.tool_names == frozenset({"terminal"})
