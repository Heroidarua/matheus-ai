from types import SimpleNamespace

import pytest

from app.agent_runner import request_agent_turn


class FakeResponse:
    def __init__(self, payload):
        self.payload = payload
        self.status_checked = False

    def raise_for_status(self):
        self.status_checked = True

    def json(self):
        return self.payload


@pytest.mark.asyncio
async def test_request_agent_turn_normalizes_native_tool_calls():
    response = FakeResponse({
        "choices": [{
            "message": {
                "content": "Vou pesquisar.",
                "tool_calls": [{
                    "function": {
                        "name": "web_search",
                        "arguments": '{"query":"ADA-M","limit":3}',
                    }
                }],
            }
        }]
    })
    requests = []

    async def request_model(messages, use_tools):
        requests.append((messages, use_tools))
        return response

    parsed = []

    def parse_tool_call(content):
        parsed.append(content)
        return ("web_search", {"query": "ADA-M", "limit": 3})

    messages = [{"role": "user", "content": "Pesquise ADA-M"}]
    result = await request_agent_turn(
        request_model, messages, use_tools=True, parse_tool_call=parse_tool_call
    )

    assert response.status_checked is True
    assert requests == [(messages, True)]
    assert result.tool_call == ("web_search", {"query": "ADA-M", "limit": 3})
    assert parsed and '"tool_calls"' in parsed[0]


@pytest.mark.asyncio
async def test_request_agent_turn_skips_tool_parsing_for_final_answer():
    response = FakeResponse({
        "choices": [{"message": {"role": "assistant", "content": "Resposta final"}}]
    })

    async def request_model(_messages, use_tools):
        assert use_tools is False
        return response

    def forbidden_parser(_content):
        raise AssertionError("tool parser must not run for final answers")

    result = await request_agent_turn(
        request_model, [{"role": "user", "content": "Oi"}],
        use_tools=False, parse_tool_call=forbidden_parser,
    )

    assert result.content == "Resposta final"
    assert result.tool_call is None
