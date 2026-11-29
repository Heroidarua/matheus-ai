import pytest

from app.dev_agent import safe_slug, _owner_folder, _project_path, _BLOCKED_COMMAND


@pytest.mark.parametrize("value,expected", [
    ("Meu Aplicativo", "meu-aplicativo"),
    ("SOS01 — Jogos & Ferramentas", "sos01-jogos-ferramentas"),
    ("  Projeto___Teste  ", "projeto-teste"),
])
def test_safe_slug_normalizes_project_names(value, expected):
    assert safe_slug(value) == expected


@pytest.mark.parametrize("value", ["", "!!!", "   "])
def test_safe_slug_rejects_empty_names(value):
    with pytest.raises(ValueError):
        safe_slug(value)


def test_project_paths_are_session_scoped_and_confined():
    first = _project_path("session-one-owner-id", "a" * 32)
    second = _project_path("session-two-owner-id", "a" * 32)
    assert first.startswith("/home/ada-runner/workspace/ada-m-dev/")
    assert first != second
    assert first.endswith("/" + "a" * 32)
    assert _owner_folder("session-one-owner-id") != _owner_folder("session-two-owner-id")


def test_project_path_rejects_untrusted_project_ids():
    from fastapi import HTTPException
    with pytest.raises(HTTPException):
        _project_path("owner", "../../etc/passwd")


@pytest.mark.parametrize("command", [
    "sudo systemctl restart ada-m",
    "echo ok && reboot",
    "cd .; useradd attacker",
    "systemctl status ada-m",
])
def test_admin_commands_are_blocked(command):
    assert _BLOCKED_COMMAND.search(command)


def test_normal_development_commands_are_not_blocked():
    for command in ("pytest -q", "npm install", "git status", "python3 app.py"):
        assert not _BLOCKED_COMMAND.search(command)


def test_dev_agent_context_is_resolved_from_the_current_session(monkeypatch):
    from types import SimpleNamespace
    from app.dev_agent import build_dev_agent_project_context
    import app.dev_agent as dev_agent

    project_id = "a" * 32
    monkeypatch.setattr(dev_agent, "_get_project", lambda owner, requested_id: {
        "id": project_id, "name": "Meu site",
        "workspace_path": "/home/ada-runner/workspace/ada-m-dev/owner/" + project_id,
    } if owner == "session-owner" and requested_id == project_id else None)
    request = SimpleNamespace(session={"companion_id": "session-owner"})

    context = build_dev_agent_project_context(request, project_id)
    assert "Projeto ativo: Meu site" in context
    assert "/home/ada-runner/workspace/ada-m-dev/owner/" + project_id in context
    assert "O terminal é iniciado automaticamente na raiz desse workspace" in context


def test_dev_agent_context_rejects_project_from_another_session(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    from app.dev_agent import build_dev_agent_project_context
    import app.dev_agent as dev_agent

    monkeypatch.setattr(dev_agent, "_get_project", lambda owner, project_id: None)
    request = SimpleNamespace(session={"companion_id": "different-session-owner"})
    with pytest.raises(HTTPException) as exc:
        build_dev_agent_project_context(request, "a" * 32)
    assert exc.value.status_code == 404



def test_dev_agent_workspace_helper_resolves_only_the_current_session_project(monkeypatch):
    from types import SimpleNamespace
    from fastapi import HTTPException
    import app.dev_agent as dev_agent

    project_id = "c" * 32
    expected = "/home/ada-runner/workspace/ada-m-dev/" + "d" * 24 + "/" + project_id
    monkeypatch.setattr(dev_agent, "_get_project", lambda owner, requested_id: {
        "id": project_id, "workspace_path": expected
    } if owner == "session-owner" and requested_id == project_id else None)
    request = SimpleNamespace(session={"companion_id": "session-owner"})

    assert dev_agent.get_dev_agent_project_workspace(request, project_id) == expected
    with pytest.raises(HTTPException) as exc:
        dev_agent.get_dev_agent_project_workspace(request, "e" * 32)
    assert exc.value.status_code == 404
