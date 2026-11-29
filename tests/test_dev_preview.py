import json
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

import app.dev_preview as preview


@pytest.mark.asyncio
async def test_preview_state_is_bound_to_current_project_session(monkeypatch):
    project_id = 'a' * 32
    owner = 'session-owner-123456'
    monkeypatch.setattr(preview, '_get_project', lambda current_owner, requested_id: {
        'id': project_id, 'workspace_path': '/home/ada-runner/workspace/ada-m-dev/work/' + project_id
    } if current_owner == owner and requested_id == project_id else None)
    state = {'owner_key': preview._preview_owner_key(owner), 'project_id': project_id, 'pid': 1234}
    async def fake_run(command):
        return {'ok': True, 'stdout': json.dumps(state)}
    monkeypatch.setattr(preview, '_run', fake_run)
    request = SimpleNamespace(session={'companion_id': owner})
    project, actual = await preview._state_for(request, project_id)
    assert project['id'] == project_id
    assert actual['pid'] == 1234


@pytest.mark.asyncio
async def test_preview_state_rejects_another_session(monkeypatch):
    project_id = 'b' * 32
    owner = 'session-owner-123456'
    monkeypatch.setattr(preview, '_get_project', lambda current_owner, requested_id: {
        'id': project_id, 'workspace_path': '/home/ada-runner/workspace/ada-m-dev/work/' + project_id
    } if current_owner == owner and requested_id == project_id else None)
    state = {'owner_key': preview._preview_owner_key('different-session-123456'), 'project_id': project_id, 'pid': 1234}
    async def fake_run(command):
        return {'ok': True, 'stdout': json.dumps(state)}
    monkeypatch.setattr(preview, '_run', fake_run)
    request = SimpleNamespace(session={'companion_id': owner})
    with pytest.raises(HTTPException) as exc:
        await preview._state_for(request, project_id)
    assert exc.value.status_code == 404


def test_preview_process_binds_only_to_loopback_and_is_detached():
    assert '127.0.0.1' in preview._START_SCRIPT
    assert 'start_new_session=True' in preview._START_SCRIPT
    assert '4173' in preview._START_SCRIPT
    assert 'killpg' in preview._START_SCRIPT
    assert 'node_modules' in preview._START_SCRIPT

@pytest.mark.asyncio
async def test_preview_token_is_bound_to_project_and_owner(monkeypatch):
    project_id = 'c' * 32
    owner = 'preview-owner-session'
    token = 'opaque-preview-token'
    monkeypatch.setattr(preview, '_get_project', lambda current_owner, requested_id: {
        'id': project_id, 'workspace_path': '/home/ada-runner/workspace/ada-m-dev/work/' + project_id
    } if current_owner == owner and requested_id == project_id else None)
    state = {'owner_key': preview._preview_owner_key(owner), 'project_id': project_id, 'pid': 1234}
    async def fake_run(command):
        return {'ok': True, 'stdout': json.dumps(state)}
    monkeypatch.setattr(preview, '_run', fake_run)
    preview._PREVIEW_TOKENS[token] = (owner, project_id, 9999999999)
    project, actual = await preview._state_for_token(token, project_id)
    assert project['id'] == project_id
    assert actual['pid'] == 1234
    with pytest.raises(HTTPException) as exc:
        await preview._state_for_token(token, 'd' * 32)
    assert exc.value.status_code == 404
    preview._PREVIEW_TOKENS.pop(token, None)


def test_preview_start_command_fits_vps_executor_limit():
    import shlex
    from app.terminal_sandbox import MAX_COMMAND_CHARS

    command = (
        f"python3 - {shlex.quote('/home/ada-runner/workspace/ada-m-dev/work/' + 'a' * 32)} "
        f"{shlex.quote('a' * 24)} {shlex.quote('a' * 32)} "
        f"<<'ADA_PREVIEW_PY'\\n{preview._START_SCRIPT}\\nADA_PREVIEW_PY"
    )
    assert len(command) <= MAX_COMMAND_CHARS
