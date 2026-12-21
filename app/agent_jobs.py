"""Persistent checkpoints and bounded history for ADA-M agent tasks."""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timezone
from typing import Any

import psycopg

_VOLATILE: dict[str, list[dict[str, Any]]] = {}
_SECRET_PATTERNS = (
    (re.compile(r"(?i)(authorization\s*[:=]\s*bearer\s+)[^\s\"']+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)((?:api[_-]?key|access[_-]?token|password|passwd|secret)\s*[:=]\s*)[^\s\"']+"), r"\1[REDACTED]"),
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|sk-[A-Za-z0-9_-]{20,})\b"), "[REDACTED]"),
)
_MAX_STATE_BYTES = 450_000


def _db(*, required: bool = False):
    """Open PostgreSQL; durable worker operations must never fall back to RAM."""
    import os
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        if required:
            raise RuntimeError("DATABASE_URL é obrigatório para a fila persistente da ADA-M.")
        return None
    try:
        return psycopg.connect(url, connect_timeout=4)
    except Exception as exc:
        print(f"Agent job database unavailable ({type(exc).__name__})")
        if required:
            raise RuntimeError("PostgreSQL indisponível; a tarefa não pode ser enfileirada/executada com segurança.") from exc
        return None


def _ensure(cur) -> None:
    cur.execute("""
        CREATE TABLE IF NOT EXISTS ada_m_agent_jobs (
            id TEXT PRIMARY KEY,
            owner_id TEXT NOT NULL,
            task TEXT NOT NULL,
            status TEXT NOT NULL,
            state JSONB NOT NULL DEFAULT '{}'::jsonb,
            created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
            updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
        )
    """)
    cur.execute("ALTER TABLE ada_m_agent_jobs ADD COLUMN IF NOT EXISTS worker_id TEXT")
    cur.execute("ALTER TABLE ada_m_agent_jobs ADD COLUMN IF NOT EXISTS lease_until TIMESTAMPTZ")
    cur.execute("ALTER TABLE ada_m_agent_jobs ADD COLUMN IF NOT EXISTS heartbeat_at TIMESTAMPTZ")
    cur.execute("ALTER TABLE ada_m_agent_jobs ADD COLUMN IF NOT EXISTS attempts INTEGER NOT NULL DEFAULT 0")
    cur.execute("""
        CREATE INDEX IF NOT EXISTS ada_m_agent_jobs_owner_updated_idx
        ON ada_m_agent_jobs(owner_id, updated_at DESC)
    """)


def _sanitize(value: Any) -> Any:
    if isinstance(value, str):
        result = value
        for pattern, replacement in _SECRET_PATTERNS:
            result = pattern.sub(replacement, result)
        return result[-16000:]
    if isinstance(value, list):
        return [_sanitize(item) for item in value[-80:]]
    if isinstance(value, dict):
        return {str(key): _sanitize(item) for key, item in value.items()}
    if value is None or isinstance(value, (bool, int, float)):
        return value
    return _sanitize(str(value))


def _clean_state(state: dict[str, Any]) -> dict[str, Any]:
    clean = _sanitize(state if isinstance(state, dict) else {})
    encoded = json.dumps(clean, ensure_ascii=False, default=str)
    if len(encoded.encode("utf-8")) > _MAX_STATE_BYTES:
        messages = clean.get("messages")
        if isinstance(messages, list):
            clean["messages"] = messages[-24:]
        events = clean.get("events")
        if isinstance(events, list):
            clean["events"] = events[-40:]
        clean["checkpoint_note"] = "Histórico reduzido para respeitar o limite de armazenamento."
        encoded = json.dumps(clean, ensure_ascii=False, default=str)
    if len(encoded.encode("utf-8")) > _MAX_STATE_BYTES:
        raise ValueError("O checkpoint excede o limite seguro de armazenamento.")
    return clean


def create_job(owner_id: str, task: str, state: dict[str, Any]) -> str:
    job_id = uuid.uuid4().hex
    save_job(owner_id, job_id, task, "running", state, create=True)
    return job_id


def save_job(
    owner_id: str,
    job_id: str,
    task: str,
    status: str,
    state: dict[str, Any],
    *,
    create: bool = False,
) -> None:
    if status not in {"queued", "running", "paused", "completed", "budget_exhausted", "failed", "cancelled"}:
        raise ValueError("Status de tarefa inválido.")
    clean = _clean_state(state)
    volatile_item = {
        "id": job_id, "owner_id": owner_id, "task": _sanitize(task),
        "status": status, "state": clean,
        "updated_at": datetime.now(timezone.utc).isoformat(),
    }
    conn = _db()
    if conn is None:
        items = _VOLATILE.setdefault(owner_id, [])
        existing = next((item for item in items if item["id"] == job_id), None)
        if existing:
            existing.update(volatile_item)
        else:
            items.append(volatile_item)
        del items[:-30]
        return
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                if create:
                    cur.execute(
                        """INSERT INTO ada_m_agent_jobs(id,owner_id,task,status,state)
                           VALUES(%s,%s,%s,%s,%s::jsonb)""",
                        (job_id, owner_id, _sanitize(task), status,
                         json.dumps(clean, ensure_ascii=False)),
                    )
                else:
                    cur.execute(
                        """UPDATE ada_m_agent_jobs
                           SET task=%s,
                               status=CASE
                                 WHEN COALESCE(state->'cancel_requested','false'::jsonb)='true'::jsonb
                                 THEN 'cancelled' ELSE %s END,
                               state=CASE
                                 WHEN COALESCE(state->'cancel_requested','false'::jsonb)='true'::jsonb
                                 THEN jsonb_set(%s::jsonb,'{cancel_requested}','true'::jsonb,true)
                                 ELSE %s::jsonb END,
                               worker_id=CASE
                                 WHEN COALESCE(state->'cancel_requested','false'::jsonb)='true'::jsonb
                                 THEN NULL ELSE worker_id END,
                               lease_until=CASE
                                 WHEN COALESCE(state->'cancel_requested','false'::jsonb)='true'::jsonb
                                 THEN NULL ELSE lease_until END,
                               heartbeat_at=CASE
                                 WHEN COALESCE(state->'cancel_requested','false'::jsonb)='true'::jsonb
                                 THEN NULL ELSE heartbeat_at END,
                               updated_at=NOW()
                           WHERE id=%s AND owner_id=%s""",
                        (_sanitize(task), status, json.dumps(clean, ensure_ascii=False),
                         json.dumps(clean, ensure_ascii=False), job_id, owner_id),
                    )
                    if cur.rowcount == 0:
                        cur.execute(
                            """INSERT INTO ada_m_agent_jobs(id,owner_id,task,status,state)
                               VALUES(%s,%s,%s,%s,%s::jsonb) ON CONFLICT(id) DO NOTHING""",
                            (job_id, owner_id, _sanitize(task), status,
                             json.dumps(clean, ensure_ascii=False)),
                        )
    except Exception as exc:
        print(f"Agent job persistence unavailable ({type(exc).__name__}); using process memory")
        items = _VOLATILE.setdefault(owner_id, [])
        existing = next((item for item in items if item["id"] == job_id), None)
        if existing:
            existing.update(volatile_item)
        else:
            items.append(volatile_item)
        del items[:-30]
    finally:
        conn.close()


def get_pending_job(owner_id: str) -> dict[str, Any] | None:
    conn = _db()
    if conn is None:
        items = _VOLATILE.get(owner_id, [])
        return next((dict(item) for item in reversed(items)
                     if item.get("status") in {"queued", "paused", "running", "budget_exhausted"}), None)
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute(
                    """SELECT id,task,status,state,created_at,updated_at
                       FROM ada_m_agent_jobs WHERE owner_id=%s
                       AND status IN ('queued','paused','running','budget_exhausted')
                       ORDER BY updated_at DESC LIMIT 1""",
                    (owner_id,),
                )
                row = cur.fetchone()
        if not row:
            return None
        state = row[3] if isinstance(row[3], dict) else json.loads(row[3] or "{}")
        return {"id": row[0], "task": row[1], "status": row[2], "state": state,
                "created_at": row[4].isoformat(), "updated_at": row[5].isoformat()}
    except Exception as exc:
        print(f"Agent job lookup unavailable ({type(exc).__name__})")
        return None
    finally:
        conn.close()


def list_jobs(owner_id: str, limit: int = 10) -> list[dict[str, Any]]:
    limit = min(max(int(limit), 1), 20)
    conn = _db()
    if conn is None:
        items = list(reversed(_VOLATILE.get(owner_id, [])))[:limit]
        return [{"id": x["id"], "task": x["task"], "status": x["status"],
                 "updated_at": x["updated_at"], "state": x["state"]} for x in items]
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute(
                    """SELECT id,task,status,state,updated_at FROM ada_m_agent_jobs
                       WHERE owner_id=%s ORDER BY updated_at DESC LIMIT %s""",
                    (owner_id, limit),
                )
                rows = cur.fetchall()
        return [{"id": row[0], "task": row[1], "status": row[2],
                 "state": row[3] if isinstance(row[3], dict) else json.loads(row[3] or "{}"),
                 "updated_at": row[4].isoformat()} for row in rows]
    except Exception as exc:
        print(f"Agent job history unavailable ({type(exc).__name__})")
        return []
    finally:
        conn.close()


def is_agent_continuation_request(message: str) -> bool:
    text = re.sub(r"\s+", " ", str(message or "").casefold()).strip()
    return bool(re.fullmatch(
        r"(?:/continuar|continuar|continue|retomar|retome|retomar tarefa|"
        r"continue de onde parou|continuar de onde parou|retome a tarefa|"
        r"pode continuar|prossiga|siga em frente)(?: por favor)?[.! ]*",
        text,
    ))


# Durable worker queue -------------------------------------------------------
# Existing chat requests still use create_job/save_job. The autonomous worker
# consumes only jobs explicitly inserted as "queued"; legacy "running" jobs
# are never stolen while an HTTP request may still own their execution.
_WORKER_LEASE_SECONDS = 90


def enqueue_job(owner_id: str, task: str, state: dict[str, Any] | None = None) -> str:
    """Create a durable job that can be claimed by an independent worker."""
    job_id = uuid.uuid4().hex
    clean = _clean_state(state or {})
    conn = _db(required=True)
    if conn is None:
        raise RuntimeError("PostgreSQL persistente é obrigatório para operações do worker.")
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute(
                    """INSERT INTO ada_m_agent_jobs(id,owner_id,task,status,state)
                       VALUES(%s,%s,%s,'queued',%s::jsonb)""",
                    (job_id, owner_id, _sanitize(task),
                     json.dumps(clean, ensure_ascii=False)),
                )
        return job_id
    finally:
        conn.close()


def claim_next_job(worker_id: str, lease_seconds: int = _WORKER_LEASE_SECONDS) -> dict[str, Any] | None:
    """Atomically reserve one queued job; safe with multiple worker processes."""
    worker_id = str(worker_id or "").strip()[:128]
    if not worker_id:
        raise ValueError("worker_id é obrigatório")
    lease_seconds = min(max(int(lease_seconds), 15), 600)
    conn = _db(required=True)
    if conn is None:
        raise RuntimeError("PostgreSQL persistente é obrigatório para operações do worker.")
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute(
                    """WITH candidate AS (
                         SELECT id FROM ada_m_agent_jobs
                         WHERE status='queued'
                         ORDER BY created_at ASC
                         FOR UPDATE SKIP LOCKED LIMIT 1
                       )
                       UPDATE ada_m_agent_jobs AS job
                       SET status='running', worker_id=%s,
                           lease_until=NOW() + (%s * INTERVAL '1 second'),
                           heartbeat_at=NOW(), attempts=job.attempts+1,
                           updated_at=NOW()
                       FROM candidate
                       WHERE job.id=candidate.id
                       RETURNING job.id,job.owner_id,job.task,job.status,job.state,
                                 job.created_at,job.updated_at,job.attempts,job.worker_id""",
                    (worker_id, lease_seconds),
                )
                row = cur.fetchone()
        if not row:
            return None
        state = row[4] if isinstance(row[4], dict) else json.loads(row[4] or "{}")
        return {
            "id": row[0], "owner_id": row[1], "task": row[2], "status": row[3],
            "state": state, "created_at": row[5].isoformat(),
            "updated_at": row[6].isoformat(), "attempts": row[7],
            "worker_id": row[8],
        }
    finally:
        conn.close()


def heartbeat_job(job_id: str, worker_id: str, lease_seconds: int = _WORKER_LEASE_SECONDS) -> bool:
    """Extend a lease only when the caller still owns the running job."""
    lease_seconds = min(max(int(lease_seconds), 15), 600)
    conn = _db(required=True)
    if conn is None:
        raise RuntimeError("PostgreSQL persistente é obrigatório para operações do worker.")
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute(
                    """UPDATE ada_m_agent_jobs
                       SET heartbeat_at=NOW(),
                           lease_until=NOW() + (%s * INTERVAL '1 second'),
                           updated_at=NOW()
                       WHERE id=%s AND status='running' AND worker_id=%s
                         AND lease_until > NOW()""",
                    (lease_seconds, job_id, worker_id),
                )
                return cur.rowcount == 1
    finally:
        conn.close()


def recover_expired_jobs() -> dict[str, int]:
    """Recover expired leases without replaying a tool call of uncertain outcome.

    Jobs checkpointed between tools return to the queue. If a tool call was
    persisted as pending, the job is paused for explicit reconciliation.
    """
    recovered = 0
    paused = 0
    conn = _db(required=True)
    if conn is None:
        raise RuntimeError("PostgreSQL persistente é obrigatório para recuperar tarefas do worker.")
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute(
                    """UPDATE ada_m_agent_jobs
                       SET status=CASE
                             WHEN COALESCE(state->'pending_tool','null'::jsonb) <> 'null'::jsonb
                             THEN 'paused' ELSE 'queued' END,
                           state=CASE
                             WHEN COALESCE(state->'pending_tool','null'::jsonb) <> 'null'::jsonb
                             THEN jsonb_set(state,'{checkpoint_note}',
                               to_jsonb('Worker interrompido durante uma ferramenta; confirme o resultado antes de repetir qualquer ação.'::text),true)
                             ELSE state END,
                           worker_id=NULL,lease_until=NULL,heartbeat_at=NULL,updated_at=NOW()
                       WHERE status='running' AND lease_until < NOW()
                       RETURNING status""",
                )
                statuses = [row[0] for row in cur.fetchall()]
        recovered = statuses.count("queued")
        paused = statuses.count("paused")
        return {"requeued": recovered, "paused_for_review": paused}
    finally:
        conn.close()


def save_worker_checkpoint(
    owner_id: str,
    job_id: str,
    worker_id: str,
    task: str,
    status: str,
    state: dict[str, Any],
) -> bool:
    """Persist a checkpoint only while this worker still owns the active lease.

    A stale worker must never overwrite a job after its lease has expired and
    another worker has claimed it. Terminal/paused states release the lease.
    """
    allowed = {"running", "paused", "completed", "budget_exhausted", "failed", "cancelled"}
    if status not in allowed:
        raise ValueError("Status de checkpoint do worker inválido.")
    worker_id = str(worker_id or "").strip()[:128]
    if not worker_id:
        raise ValueError("worker_id é obrigatório")
    clean = _clean_state(state)
    conn = _db(required=True)
    if conn is None:
        raise RuntimeError("PostgreSQL persistente é obrigatório para checkpoints do worker.")
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute(
                    """UPDATE ada_m_agent_jobs
                       SET task=%s,
                           status=CASE
                             WHEN COALESCE(state->'cancel_requested','false'::jsonb)='true'::jsonb
                              AND NOT (%s='paused' AND %s)
                             THEN 'cancelled' ELSE %s END,
                           state=CASE
                             WHEN COALESCE(state->'cancel_requested','false'::jsonb)='true'::jsonb
                             THEN jsonb_set(%s::jsonb,'{cancel_requested}','true'::jsonb,true)
                             ELSE %s::jsonb END,
                           updated_at=NOW(),
                           worker_id=CASE
                             WHEN %s='running'
                              AND COALESCE(state->'cancel_requested','false'::jsonb)<>'true'::jsonb
                             THEN worker_id ELSE NULL END,
                           lease_until=CASE
                             WHEN %s='running'
                              AND COALESCE(state->'cancel_requested','false'::jsonb)<>'true'::jsonb
                             THEN lease_until ELSE NULL END,
                           heartbeat_at=CASE
                             WHEN %s='running'
                              AND COALESCE(state->'cancel_requested','false'::jsonb)<>'true'::jsonb
                             THEN heartbeat_at ELSE NULL END
                       WHERE id=%s AND owner_id=%s
                         AND status='running' AND worker_id=%s
                         AND lease_until > NOW()""",
                    (
                        _sanitize(task), status, bool(clean.get("pending_tool")), status,
                        json.dumps(clean, ensure_ascii=False),
                        json.dumps(clean, ensure_ascii=False),
                        status, status, status, job_id, owner_id, worker_id,
                    ),
                )
                return cur.rowcount == 1
    finally:
        conn.close()


def get_job(owner_id: str, job_id: str) -> dict[str, Any] | None:
    """Read one durable job without exposing jobs owned by another account."""
    conn = _db(required=True)
    if conn is None:
        raise RuntimeError("PostgreSQL persistente é obrigatório para consultar tarefas do worker.")
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute(
                    """SELECT id,task,status,state,created_at,updated_at,
                              worker_id,lease_until,heartbeat_at,attempts
                       FROM ada_m_agent_jobs
                       WHERE id=%s AND owner_id=%s LIMIT 1""",
                    (job_id, owner_id),
                )
                row = cur.fetchone()
        if not row:
            return None
        state = row[3] if isinstance(row[3], dict) else json.loads(row[3] or "{}")
        return {
            "id": row[0], "task": row[1], "status": row[2], "state": state,
            "created_at": row[4].isoformat() if row[4] else None,
            "updated_at": row[5].isoformat() if row[5] else None,
            "worker_id": row[6],
            "lease_until": row[7].isoformat() if row[7] else None,
            "heartbeat_at": row[8].isoformat() if row[8] else None,
            "attempts": row[9],
        }
    finally:
        conn.close()



def is_job_cancellation_requested(owner_id: str, job_id: str) -> bool:
    """Read the cooperative cancellation flag for a running job owned by this account."""
    conn = _db(required=True)
    if conn is None:
        raise RuntimeError("PostgreSQL persistente é obrigatório para consultar cancelamento.")
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute(
                    """SELECT COALESCE(state->'cancel_requested','false'::jsonb) = 'true'::jsonb
                       FROM ada_m_agent_jobs
                       WHERE id=%s AND owner_id=%s AND status IN ('running','cancelled') LIMIT 1""",
                    (job_id, owner_id),
                )
                row = cur.fetchone()
        return bool(row and row[0])
    finally:
        conn.close()



def finalize_job_cancellation(
    owner_id: str, job_id: str, task: str, state: dict[str, Any]
) -> bool:
    """Finalize a cooperative cancellation without a volatile fallback."""
    clean = _clean_state(state)
    conn = _db(required=True)
    if conn is None:
        raise RuntimeError("PostgreSQL persistente é obrigatório para concluir cancelamento.")
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute(
                    """UPDATE ada_m_agent_jobs
                       SET task=%s,status='cancelled',state=%s::jsonb,
                           worker_id=NULL,lease_until=NULL,heartbeat_at=NULL,updated_at=NOW()
                       WHERE id=%s AND owner_id=%s AND status='running'
                         AND state->'cancel_requested'='true'::jsonb""",
                    (_sanitize(task), json.dumps(clean, ensure_ascii=False), job_id, owner_id),
                )
                return cur.rowcount == 1
    finally:
        conn.close()


def request_job_cancellation(owner_id: str, job_id: str) -> str:
    """Cancel queued/paused jobs immediately; signal running jobs cooperatively.

    A running tool call is not force-killed: the runtime must observe the
    cancel_requested checkpoint between tool calls before stopping safely.
    """
    conn = _db(required=True)
    if conn is None:
        raise RuntimeError("PostgreSQL persistente é obrigatório para cancelar tarefas do worker.")
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute(
                    """UPDATE ada_m_agent_jobs
                       SET status=CASE
                             WHEN status IN ('queued','paused','budget_exhausted') AND COALESCE(state->'pending_tool','null'::jsonb)='null'::jsonb THEN 'cancelled'
                             ELSE status END,
                           state=CASE
                             WHEN status='running'
                             THEN jsonb_set(COALESCE(state,'{}'::jsonb),
                                            '{cancel_requested}','true'::jsonb,true)
                             ELSE COALESCE(state,'{}'::jsonb) END,
                           worker_id=CASE WHEN status IN ('queued','paused','budget_exhausted') AND COALESCE(state->'pending_tool','null'::jsonb)='null'::jsonb THEN NULL ELSE worker_id END,
                           lease_until=CASE WHEN status IN ('queued','paused','budget_exhausted') AND COALESCE(state->'pending_tool','null'::jsonb)='null'::jsonb THEN NULL ELSE lease_until END,
                           heartbeat_at=CASE WHEN status IN ('queued','paused','budget_exhausted') AND COALESCE(state->'pending_tool','null'::jsonb)='null'::jsonb THEN NULL ELSE heartbeat_at END,
                           updated_at=NOW()
                       WHERE id=%s AND owner_id=%s
                         AND status IN ('queued','paused','running','budget_exhausted')
                       RETURNING status""",
                    (job_id, owner_id),
                )
                row = cur.fetchone()
        if not row:
            return "not_found_or_finished"
        if row[0] == "cancelled":
            return "cancelled"
        if row[0] == "paused":
            return "paused_uncertain"
        return "cancellation_requested"
    finally:
        conn.close()


def requeue_paused_job(owner_id: str, job_id: str, state: dict[str, Any]) -> bool:
    """Requeue a paused job only when no side-effect outcome is uncertain."""
    clean = _clean_state(state)
    conn = _db(required=True)
    if conn is None:
        raise RuntimeError("PostgreSQL persistente é obrigatório para retomar tarefas.")
    try:
        with conn:
            with conn.cursor() as cur:
                _ensure(cur)
                cur.execute(
                    """UPDATE ada_m_agent_jobs
                       SET status='queued',state=%s::jsonb,worker_id=NULL,
                           lease_until=NULL,heartbeat_at=NULL,updated_at=NOW()
                       WHERE id=%s AND owner_id=%s AND status IN ('paused','budget_exhausted')
                         AND COALESCE(state->'pending_tool','null'::jsonb)='null'::jsonb""",
                    (json.dumps(clean, ensure_ascii=False), job_id, owner_id),
                )
                return cur.rowcount == 1
    finally:
        conn.close()
