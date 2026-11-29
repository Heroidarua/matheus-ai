import pytest

from app import terminal_sandbox


def test_validate_command_accepts_shell_text():
    assert terminal_sandbox.validate_command("  pwd && ls -la  ") == "pwd && ls -la"


@pytest.mark.parametrize("value", ["", "   ", None, 12, "x" * 4001, "pwd\x00ls"])
def test_validate_command_rejects_invalid_input(value):
    with pytest.raises(ValueError):
        terminal_sandbox.validate_command(value)


def test_terminal_is_disabled_without_vps_credentials(monkeypatch):
    monkeypatch.delenv("ADA_EXECUTOR_URL", raising=False)
    monkeypatch.delenv("ADA_EXECUTOR_TOKEN", raising=False)
    assert not terminal_sandbox.is_terminal_configured()


def test_terminal_requires_both_vps_credentials(monkeypatch):
    monkeypatch.setenv("ADA_EXECUTOR_URL", "http://127.0.0.1:8000")
    monkeypatch.delenv("ADA_EXECUTOR_TOKEN", raising=False)
    assert not terminal_sandbox.is_terminal_configured()
    monkeypatch.setenv("ADA_EXECUTOR_TOKEN", "internal-test-token")
    assert terminal_sandbox.is_terminal_configured()


def test_vps_terminal_uses_only_bearer_authentication(monkeypatch):
    monkeypatch.setenv("ADA_EXECUTOR_URL", "http://127.0.0.1:8000")
    monkeypatch.setenv("ADA_EXECUTOR_TOKEN", "internal-test-token")
    monkeypatch.delenv("CF_ACCESS_CLIENT_ID", raising=False)
    monkeypatch.delenv("CF_ACCESS_CLIENT_SECRET", raising=False)
    settings = terminal_sandbox._vps_settings()
    assert settings is not None
    url, headers = settings
    assert url == "http://127.0.0.1:8000"
    assert headers == {"Authorization": "Bearer internal-test-token"}
    assert terminal_sandbox.is_terminal_configured()


@pytest.mark.asyncio
async def test_vps_executor_streams_real_command_output(monkeypatch):
    monkeypatch.setenv("ADA_EXECUTOR_URL", "https://executor.example.test/")
    monkeypatch.setenv("ADA_EXECUTOR_TOKEN", "internal-test-token")
    monkeypatch.setenv("ADA_EXECUTOR_TIMEOUT", "37")

    captured = {}
    events = []

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_lines(self):
            yield "event: start"
            yield 'data: {"status":"running"}'
            yield ""
            yield "event: output"
            yield 'data: {"stream":"stdout","text":"/home/ada-runner/"}'
            yield ""
            yield "event: output"
            yield 'data: {"stream":"stdout","text":"workspace\\n"}'
            yield ""
            yield "event: complete"
            yield 'data: {"status":"completed","returncode":0}'
            yield ""

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            captured["timeout"] = kwargs.get("timeout")

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, method, url, *, headers, json):
            captured.update({"method": method, "url": url, "headers": headers, "json": json})
            return FakeResponse()

    monkeypatch.setattr(terminal_sandbox.httpx, "AsyncClient", FakeAsyncClient)

    async def on_event(event):
        events.append(event)

    result = await terminal_sandbox.run_terminal_command({}, "pwd", on_event=on_event)

    assert captured["method"] == "POST"
    assert captured["url"] == "https://executor.example.test/execute/stream"
    assert captured["headers"]["Authorization"] == "Bearer internal-test-token"
    assert captured["json"] == {"command": "pwd", "timeout": 37}
    assert result["ok"] is True
    assert result["exit_code"] == 0
    assert result["stdout"] == "/home/ada-runner/workspace\n"
    assert result["workspace"] == "/home/ada-runner/workspace"
    assert result["executor"] == "VPS"
    assert [event["event"] for event in events] == ["start", "output", "output", "complete"]


@pytest.mark.asyncio
async def test_vps_executor_reports_nonzero_exit_code_without_faking_success(monkeypatch):
    monkeypatch.setenv("ADA_EXECUTOR_URL", "https://executor.example.test")
    monkeypatch.setenv("ADA_EXECUTOR_TOKEN", "internal-test-token")

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def aiter_lines(self):
            yield "event: output"
            yield 'data: {"stream":"stderr","text":"nmap: not found"}'
            yield ""
            yield "event: complete"
            yield 'data: {"status":"completed","returncode":127}'
            yield ""

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        def stream(self, *args, **kwargs):
            return FakeResponse()

    monkeypatch.setattr(terminal_sandbox.httpx, "AsyncClient", FakeAsyncClient)

    result = await terminal_sandbox.run_terminal_command({}, "nmap --version")

    assert result["ok"] is False
    assert result["exit_code"] == 127
    assert result["stderr"] == "nmap: not found"



@pytest.mark.asyncio
async def test_vps_admin_diagnostics_uses_authenticated_read_only_route(monkeypatch):
    monkeypatch.setenv("ADA_EXECUTOR_URL", "https://executor.example.test/")
    monkeypatch.setenv("ADA_EXECUTOR_TOKEN", "internal-test-token")
    captured = {}

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"ok": True, "operation": "diagnostics", "output": "hostname=test-vps\nservice.ada-executor.service=active"}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, *, headers):
            captured.update({"url": url, "headers": headers})
            return FakeResponse()

    monkeypatch.setattr(terminal_sandbox.httpx, "AsyncClient", FakeAsyncClient)

    result = await terminal_sandbox.run_terminal_command({}, "ada-admin diagnostics")

    assert captured["url"] == "https://executor.example.test/admin/diagnostics"
    assert captured["headers"]["Authorization"] == "Bearer internal-test-token"
    assert result["ok"] is True
    assert "hostname=test-vps" in result["stdout"]
    assert result["executor"] == "VPS administrativo somente leitura"


@pytest.mark.asyncio
async def test_vps_admin_install_status_uses_fixed_read_only_route(monkeypatch):
    monkeypatch.setenv("ADA_EXECUTOR_URL", "https://executor.example.test")
    monkeypatch.setenv("ADA_EXECUTOR_TOKEN", "internal-test-token")
    captured = {}

    class FakeResponse:
        status_code = 200

        def raise_for_status(self):
            return None

        def json(self):
            return {"ok": True, "operation": "install-tools-status", "output": "Result=success"}

    class FakeAsyncClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, *, headers):
            captured["url"] = url
            return FakeResponse()

    monkeypatch.setattr(terminal_sandbox.httpx, "AsyncClient", FakeAsyncClient)

    result = await terminal_sandbox.run_terminal_command({}, "ada-admin install-tools-status")

    assert captured["url"] == "https://executor.example.test/admin/install-tools/status"
    assert result["ok"] is True
    assert "Result=success" in result["stdout"]


@pytest.mark.asyncio
async def test_vps_admin_rejects_unlisted_operation_without_network_call(monkeypatch):
    async def unexpected_client(*args, **kwargs):
        raise AssertionError("unknown admin operation must not reach the VPS")

    monkeypatch.setattr(terminal_sandbox.httpx, "AsyncClient", unexpected_client)
    result = await terminal_sandbox.run_terminal_command({}, "ada-admin restart ssh")

    assert result["ok"] is False
    assert "não autorizada" in result["error"].lower()



@pytest.mark.asyncio
async def test_dev_agent_terminal_starts_in_the_authenticated_project_workspace(monkeypatch):
    workspace = "/home/ada-runner/workspace/ada-m-dev/" + "a" * 24 + "/" + "b" * 32
    captured = {}

    async def fake_run(command, on_event=None):
        captured["command"] = command
        return {"ok": True, "exit_code": 0, "stdout": workspace + "\\n", "stderr": ""}

    monkeypatch.setattr(terminal_sandbox, "_run_on_vps", fake_run)
    monkeypatch.setattr(terminal_sandbox, "is_terminal_configured", lambda: True)
    result = await terminal_sandbox.run_terminal_command(
        {"_ada_dev_workspace": workspace}, "pwd"
    )

    assert captured["command"] == f"cd -- {workspace} && pwd"
    assert result["workspace"] == workspace
    assert result["project_workspace"] is True
    assert result["ok"] is True


@pytest.mark.asyncio
async def test_dev_agent_terminal_rejects_workspace_outside_project_root(monkeypatch):
    async def unexpected_run(*args, **kwargs):
        raise AssertionError("invalid project paths must not reach the executor")

    monkeypatch.setattr(terminal_sandbox, "_run_on_vps", unexpected_run)
    result = await terminal_sandbox.run_terminal_command(
        {"_ada_dev_workspace": "/home/ada-runner/workspace"}, "pwd"
    )

    assert result["ok"] is False
    assert "workspace" in result["error"].lower()


@pytest.mark.asyncio
async def test_dev_agent_terminal_rejects_command_that_exceeds_executor_limit_after_scoping():
    workspace = "/home/ada-runner/workspace/ada-m-dev/" + "a" * 24 + "/" + "b" * 32
    result = await terminal_sandbox.run_terminal_command(
        {"_ada_dev_workspace": workspace}, "echo " + "x" * 3950
    )

    assert result["ok"] is False
    assert "limite" in result["error"].lower()
