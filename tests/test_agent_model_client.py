import pytest

from app.agent_model_client import AgentModelClient


class Response:
    def __init__(self, status_code, headers=None):
        self.status_code = status_code
        self.headers = headers or {}


@pytest.mark.asyncio
async def test_model_client_copies_payload_and_sets_tool_budget():
    calls = []

    async def request(client, payload, headers, base_url):
        calls.append((payload, headers, base_url))
        return Response(200)

    base_payload = {"model": "gemma", "temperature": 0.7}
    client = AgentModelClient(
        base_payload=base_payload,
        request_completion=request,
        headers={"Authorization": "Bearer primary"},
        base_url="https://model.example/v1",
        tool_call_max_tokens=1234,
    )

    messages = [{"role": "user", "content": "hello"}]
    response = await client.complete(object(), messages, use_tools=True)

    assert response.status_code == 200
    assert calls[0][0] == {
        "model": "gemma",
        "temperature": 0.7,
        "messages": messages,
        "max_tokens": 1234,
    }
    assert base_payload == {"model": "gemma", "temperature": 0.7}


@pytest.mark.asyncio
async def test_model_client_falls_back_on_inferx_rate_limit():
    calls = []

    async def request(client, payload, headers, base_url):
        calls.append((payload, headers, base_url))
        return Response(429) if len(calls) == 1 else Response(200)

    model_client = AgentModelClient(
        base_payload={"model": "coder", "max_tokens": 500},
        request_completion=request,
        headers={"Authorization": "Bearer inferx"},
        base_url="https://inferx.example/v1",
        inferx_selected=True,
        fallback_base_url="https://primary.example/v1",
        fallback_model_name="gemma",
        fallback_headers={"Authorization": "Bearer primary"},
    )

    response = await model_client.complete(object(), [{"role": "user", "content": "code"}], True)

    assert response.status_code == 200
    assert len(calls) == 2
    assert calls[1][0]["model"] == "gemma"
    assert calls[1][1] == {"Authorization": "Bearer primary"}
    assert calls[1][2] == "https://primary.example/v1"


@pytest.mark.asyncio
async def test_model_client_falls_back_to_primary_on_provider_5xx():
    calls = []

    async def request(client, payload, headers, base_url):
        calls.append((payload, headers, base_url))
        return Response(503) if len(calls) == 1 else Response(200)

    model_client = AgentModelClient(
        base_payload={"model": "qwen4", "max_tokens": 500},
        request_completion=request,
        headers={"Authorization": "Bearer experimental"},
        base_url="https://experimental.example/v1",
        inferx_selected=True,
        fallback_base_url="https://primary.example/v1",
        fallback_model_name="gemma",
        fallback_headers={"Authorization": "Bearer primary"},
    )

    response = await model_client.complete(
        object(), [{"role": "user", "content": "hello"}], False
    )

    assert response.status_code == 200
    assert len(calls) == 2
    assert calls[1][0]["model"] == "gemma"
    assert calls[1][1] == {"Authorization": "Bearer primary"}
    assert calls[1][2] == "https://primary.example/v1"


@pytest.mark.asyncio
async def test_model_client_does_not_hide_experimental_auth_errors():
    calls = []

    async def request(client, payload, headers, base_url):
        calls.append((payload, headers, base_url))
        return Response(401)

    model_client = AgentModelClient(
        base_payload={"model": "qwen4"},
        request_completion=request,
        headers={"Authorization": "Bearer invalid"},
        base_url="https://experimental.example/v1",
        inferx_selected=True,
        fallback_base_url="https://primary.example/v1",
        fallback_model_name="gemma",
        fallback_headers={"Authorization": "Bearer primary"},
    )

    response = await model_client.complete(
        object(), [{"role": "user", "content": "hello"}], False
    )

    assert response.status_code == 401
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_model_client_retries_transient_status(monkeypatch):
    calls = []

    async def request(client, payload, headers, base_url):
        calls.append(payload)
        return Response(503) if len(calls) < 2 else Response(200)

    async def no_wait(_seconds):
        return None

    import app.agent_model_client as module
    monkeypatch.setattr(module.asyncio, "sleep", no_wait)
    model_client = AgentModelClient(
        base_payload={"model": "gemma"},
        request_completion=request,
        headers={},
        base_url="https://model.example/v1",
    )
    response = await model_client.complete(
        object(), [{"role": "user", "content": "hello"}], False
    )

    assert response.status_code == 200
    assert len(calls) == 2

@pytest.mark.asyncio
async def test_model_client_uses_configured_fallback_after_transient_retries(monkeypatch):
    calls = []

    async def request(client, payload, headers, base_url):
        calls.append((dict(payload), headers, base_url))
        return Response(503)

    async def no_wait(_seconds):
        return None

    import app.agent_model_client as module
    monkeypatch.setattr(module.asyncio, "sleep", no_wait)
    model_client = AgentModelClient(
        base_payload={"model": "deepseek-v4.1-flash"},
        request_completion=request,
        headers={"Authorization": "Bearer ollama"},
        base_url="https://ollama.com/v1",
        fallback_base_url="https://ollama.com/v1",
        fallback_model_name="gemma4:31b",
        fallback_on_transient=True,
    )
    response = await model_client.complete(object(), [{"role": "user", "content": "hello"}], False)
    assert response.status_code == 503
    assert len(calls) == 4
    assert calls[-1][0]["model"] == "gemma4:31b"
    assert calls[-1][1] == {"Authorization": "Bearer ollama"}
    assert calls[-1][2] == "https://ollama.com/v1"


@pytest.mark.asyncio
@pytest.mark.parametrize("status_code", [401, 403, 404, 402])
async def test_model_client_does_not_use_configured_fallback_for_non_transient_errors(status_code):
    calls = []

    async def request(client, payload, headers, base_url):
        calls.append(payload)
        return Response(status_code)

    model_client = AgentModelClient(
        base_payload={"model": "deepseek-v4.1-flash"},
        request_completion=request,
        headers={},
        base_url="https://ollama.com/v1",
        fallback_base_url="https://ollama.com/v1",
        fallback_model_name="gemma4:31b",
        fallback_on_transient=True,
    )
    response = await model_client.complete(object(), [{"role": "user", "content": "hello"}], False)
    assert response.status_code == status_code
    assert len(calls) == 1


@pytest.mark.asyncio
async def test_model_client_does_not_fallback_when_primary_recovers(monkeypatch):
    calls = []

    async def request(client, payload, headers, base_url):
        calls.append(payload)
        return Response(503) if len(calls) == 1 else Response(200)

    async def no_wait(_seconds):
        return None

    import app.agent_model_client as module
    monkeypatch.setattr(module.asyncio, "sleep", no_wait)
    model_client = AgentModelClient(
        base_payload={"model": "deepseek-v4.1-flash"},
        request_completion=request,
        headers={},
        base_url="https://ollama.com/v1",
        fallback_base_url="https://ollama.com/v1",
        fallback_model_name="gemma4:31b",
        fallback_on_transient=True,
    )
    response = await model_client.complete(object(), [{"role": "user", "content": "hello"}], False)
    assert response.status_code == 200
    assert len(calls) == 2
    assert calls[0]["model"] == "deepseek-v4.1-flash"
    assert calls[1]["model"] == "deepseek-v4.1-flash"
