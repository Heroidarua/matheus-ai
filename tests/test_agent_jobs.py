import pytest

from app import agent_jobs


def test_job_checkpoint_and_history_are_scoped_to_owner(monkeypatch):
    monkeypatch.setattr(agent_jobs, "_db", lambda: None)
    owner = "session-one"
    job_id = agent_jobs.create_job(owner, "Auditar meu site", {
        "messages": [{"role": "user", "content": "Auditar meu site"}],
        "terminal_calls_total": 2,
        "events": [{"command": "nmap -p 80,443 example.test", "ok": True}],
    })
    pending = agent_jobs.get_pending_job(owner)
    assert pending is not None
    assert pending["id"] == job_id
    assert pending["state"]["terminal_calls_total"] == 2
    assert agent_jobs.get_pending_job("another-session") is None

    agent_jobs.save_job(owner, job_id, "Auditar meu site", "paused", {
        "messages": [{"role": "assistant", "content": "Parei no checkpoint."}],
        "terminal_calls_total": 6,
        "events": [{"command": "nmap -p 80,443 example.test", "ok": True}],
    })
    history = agent_jobs.list_jobs(owner)
    assert history[0]["status"] == "paused"
    assert history[0]["state"]["terminal_calls_total"] == 6


def test_completed_jobs_are_not_returned_as_pending(monkeypatch):
    monkeypatch.setattr(agent_jobs, "_db", lambda: None)
    owner = "session-completed"
    job_id = agent_jobs.create_job(owner, "Verificar versão", {"messages": []})
    agent_jobs.save_job(owner, job_id, "Verificar versão", "completed", {"messages": []})
    assert agent_jobs.get_pending_job(owner) is None


def test_checkpoint_redacts_secrets(monkeypatch):
    monkeypatch.setattr(agent_jobs, "_db", lambda: None)
    owner = "session-secret"
    job_id = agent_jobs.create_job(owner, "Teste seguro", {
        "messages": [{"role": "user", "content": "Authorization: Bearer abcdefghijklmnop"}],
    })
    saved = agent_jobs.get_pending_job(owner)
    assert "[REDACTED]" in saved["state"]["messages"][0]["content"]
    assert "abcdefghijklmnop" not in saved["state"]["messages"][0]["content"]


@pytest.mark.parametrize("message", [
    "continuar", "Continue de onde parou", "retomar tarefa", "/continuar",
    "pode continuar", "prossiga",
])
def test_detects_agent_continuation_request(message):
    assert agent_jobs.is_agent_continuation_request(message)


@pytest.mark.parametrize("message", [
    "continue explicando o que é Linux",
    "quero continuar um novo projeto",
    "como retomar uma tarefa?",
    "continuar agora com outra coisa",
])
def test_does_not_overmatch_agent_continuation_request(message):
    assert not agent_jobs.is_agent_continuation_request(message)


def test_worker_queue_fails_closed_without_postgres(monkeypatch):
    monkeypatch.setattr(agent_jobs, "_db", lambda **kwargs: None)
    with pytest.raises(RuntimeError, match="PostgreSQL persistente"):
        agent_jobs.enqueue_job("owner-queue", "Executar tarefa", {"messages": []})
    with pytest.raises(RuntimeError, match="PostgreSQL persistente"):
        agent_jobs.claim_next_job("worker-a")
    with pytest.raises(RuntimeError, match="PostgreSQL persistente"):
        agent_jobs.heartbeat_job("job-1", "worker-a")
    with pytest.raises(RuntimeError, match="PostgreSQL persistente"):
        agent_jobs.recover_expired_jobs()

class _FakeCursor:
    def __init__(self, rowcount):
        self.rowcount = rowcount
        self.statements = []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execute(self, query, params=None):
        self.statements.append((query, params))


class _FakeConnection:
    def __init__(self, rowcount):
        self.cursor_instance = _FakeCursor(rowcount)
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def cursor(self):
        return self.cursor_instance

    def close(self):
        self.closed = True


@pytest.mark.parametrize("rowcount,expected", [(1, True), (0, False)])
def test_worker_checkpoint_requires_current_lease_owner(monkeypatch, rowcount, expected):
    conn = _FakeConnection(rowcount)
    monkeypatch.setattr(agent_jobs, "_db", lambda **kwargs: conn)
    saved = agent_jobs.save_worker_checkpoint(
        "owner-1", "job-1", "worker-current", "Tarefa", "completed",
        {"messages": [{"role": "assistant", "content": "Concluído"}]},
    )
    assert saved is expected
    update_sql, params = conn.cursor_instance.statements[-1]
    assert "status='running' AND worker_id=%s" in update_sql
    assert "lease_until > NOW()" in update_sql
    assert params[-1] == "worker-current"
    assert conn.closed


@pytest.mark.parametrize("rowcount,expected", [(1, True), (0, False)])
def test_worker_heartbeat_cannot_revive_an_expired_lease(monkeypatch, rowcount, expected):
    conn = _FakeConnection(rowcount)
    monkeypatch.setattr(agent_jobs, "_db", lambda **kwargs: conn)
    result = agent_jobs.heartbeat_job("job-1", "worker-a", lease_seconds=45)
    assert result is expected
    sql, params = conn.cursor_instance.statements[-1]
    assert "status='running' AND worker_id=%s" in sql
    assert "lease_until > NOW()" in sql
    assert params == (45, "job-1", "worker-a")
    assert conn.closed


def test_worker_checkpoint_rejects_queued_status(monkeypatch):
    def unexpected_db(**kwargs):
        pytest.fail("Não deve abrir o banco para status inválido")
    monkeypatch.setattr(agent_jobs, "_db", unexpected_db)
    with pytest.raises(ValueError, match="Status de checkpoint"):
        agent_jobs.save_worker_checkpoint(
            "owner-1", "job-1", "worker-a", "Tarefa", "queued", {},
        )


class _FetchCursor(_FakeCursor):
    def __init__(self, row=None):
        super().__init__(1 if row else 0)
        self.row = row

    def fetchone(self):
        return self.row


class _FetchConnection(_FakeConnection):
    def __init__(self, row=None):
        super().__init__(1 if row else 0)
        self.cursor_instance = _FetchCursor(row)


def test_get_job_is_scoped_to_owner_and_requires_durable_database(monkeypatch):
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    row = ("job-1", "Tarefa", "running", {"step_count": 2}, now, now,
           "worker-a", now, now, 1)
    conn = _FetchConnection(row)
    monkeypatch.setattr(agent_jobs, "_db", lambda **kwargs: conn)
    job = agent_jobs.get_job("owner-1", "job-1")
    assert job["id"] == "job-1"
    assert job["state"]["step_count"] == 2
    sql, params = conn.cursor_instance.statements[-1]
    assert "WHERE id=%s AND owner_id=%s" in sql
    assert params == ("job-1", "owner-1")
    assert conn.closed


@pytest.mark.parametrize(
    "row,expected",
    [(("cancelled",), "cancelled"),
     (("running",), "cancellation_requested"),
     (None, "not_found_or_finished")],
)
def test_job_cancellation_is_owner_scoped_and_cooperative(monkeypatch, row, expected):
    conn = _FetchConnection(row)
    monkeypatch.setattr(agent_jobs, "_db", lambda **kwargs: conn)
    result = agent_jobs.request_job_cancellation("owner-1", "job-1")
    assert result == expected
    sql, params = conn.cursor_instance.statements[-1]
    assert "WHERE id=%s AND owner_id=%s" in sql
    assert "cancel_requested" in sql
    assert params == ("job-1", "owner-1")
    assert conn.closed


@pytest.mark.parametrize("row,expected", [
    ((True,), True),
    ((False,), False),
    (None, False),
])
def test_job_cancellation_flag_is_owner_scoped(monkeypatch, row, expected):
    conn = _FetchConnection(row)
    monkeypatch.setattr(agent_jobs, "_db", lambda **kwargs: conn)
    assert agent_jobs.is_job_cancellation_requested("owner-1", "job-1") is expected
    sql, params = conn.cursor_instance.statements[-1]
    assert "WHERE id=%s AND owner_id=%s AND status IN ('running','cancelled')" in sql
    assert params == ("job-1", "owner-1")
    assert conn.closed


def test_job_cancellation_flag_requires_durable_database(monkeypatch):
    monkeypatch.setattr(agent_jobs, "_db", lambda **kwargs: None)
    with pytest.raises(RuntimeError, match="PostgreSQL persistente"):
        agent_jobs.is_job_cancellation_requested("owner-1", "job-1")


@pytest.mark.parametrize("rowcount,expected", [(1, True), (0, False)])
def test_finalize_job_cancellation_requires_existing_signal(monkeypatch, rowcount, expected):
    conn = _FakeConnection(rowcount)
    monkeypatch.setattr(agent_jobs, "_db", lambda **kwargs: conn)
    result = agent_jobs.finalize_job_cancellation(
        "owner-1", "job-1", "Tarefa", {"cancel_requested": True, "step_count": 3},
    )
    assert result is expected
    sql, params = conn.cursor_instance.statements[-1]
    assert "status='running'" in sql
    assert "state->'cancel_requested'='true'::jsonb" in sql
    assert params[2:] == ("job-1", "owner-1")
    assert conn.closed


def test_runtime_checkpoint_preserves_cancel_requested_signal(monkeypatch):
    conn = _FakeConnection(1)
    monkeypatch.setattr(agent_jobs, "_db", lambda **kwargs: conn)
    agent_jobs.save_job(
        "owner-1", "job-1", "Tarefa", "running",
        {"messages": [], "step_count": 4},
    )
    sql, params = conn.cursor_instance.statements[-1]
    assert "THEN 'cancelled' ELSE %s END" in sql
    assert "jsonb_set(%s::jsonb,'{cancel_requested}','true'::jsonb,true)" in sql
    assert params[-2:] == ("job-1", "owner-1")
    assert conn.closed
