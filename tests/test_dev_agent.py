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
