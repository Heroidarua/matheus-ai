"""Authenticated HTTP API for enqueueing and observing durable ADA-M jobs.

Only this adapter uses FastAPI Request/session state. The background runner
receives the stable owner ID and non-secret job checkpoint, never a Request.
"""
from __future__ import annotations

import secrets
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

from app.access_control import require_chat_access
from app.agent_jobs import (
    enqueue_job,
    get_job,
    get_pending_job,
    request_job_cancellation,
    requeue_paused_job,
)

router = APIRouter(tags=["ADA-M Agent Jobs"])


class AgentJobMessage(BaseModel):
    role: str = Field(pattern="^(user|assistant)$")
    content: str = Field(max_length=40000)


class AgentJobReconcileRequest(BaseModel):
    outcome: str = Field(pattern="^(completed|not_executed)$")
    details: str = Field(min_length=5, max_length=1000)


class AgentJobCreateRequest(BaseModel):
    task: str = Field(min_length=1, max_length=8000)
    conversation_id: str | None = Field(
        default=None, min_length=8, max_length=128,
        pattern="^[A-Za-z0-9_-]+$",
    )
    mode: str = Field(
        default="agente",
        pattern="^(normal|livre|programador|estudo|criativo|agente)$",
    )
    response_length: str = Field(
        default="detalhada", pattern="^(curta|normal|detalhada)$"
    )
    messages: list[AgentJobMessage] = Field(default_factory=list, max_length=18)
    dev_agent_project_id: str | None = Field(default=None, pattern="^[a-f0-9]{32}$")
    web_search: bool = False


def _owner_id(request: Request) -> str:
    owner_id = request.session.get("companion_id")
    if not isinstance(owner_id, str) or len(owner_id) < 12:
        owner_id = secrets.token_urlsafe(32)
        request.session["companion_id"] = owner_id
    return owner_id


@router.post("/api/agent/jobs", status_code=202)
async def create_agent_job_api(payload: AgentJobCreateRequest, request: Request) -> dict[str, Any]:
    """Queue an authenticated task for the independent worker."""
    require_chat_access(request)
    task = payload.task.strip()
    if not task:
        raise HTTPException(status_code=422, detail="A tarefa não pode ficar vazia.")

    from app import main

    client_ip = request.client.host if request.client else "desconhecido"
    if not main.check_rate_limit(client_ip):
        raise HTTPException(status_code=429, detail="Muitas tarefas. Aguarde um minuto antes de enfileirar outra.")
    owner_id = _owner_id(request)
    if payload.dev_agent_project_id:
        from app.dev_agent import _get_project, _project_path
        project = _get_project(owner_id, payload.dev_agent_project_id)
        if not project or project.get("workspace_path") != _project_path(owner_id, payload.dev_agent_project_id):
            raise HTTPException(status_code=404, detail="Projeto do modo Desenvolvedor não encontrado nesta sessão.")

    history = [
        {"role": item.role, "content": item.content}
        for item in payload.messages
    ]
    if history and not any(item["role"] == "user" for item in history):
        raise HTTPException(status_code=422, detail="O histórico precisa conter uma mensagem do usuário.")
    if history:
        last_user = next(item["content"].strip() for item in reversed(history) if item["role"] == "user")
        if last_user != task:
            history.append({"role": "user", "content": task})
    else:
        history = [{"role": "user", "content": task}]

    try:
        await __import__("asyncio").to_thread(
            main.remember_long_term_memory, owner_id, task
        )
        recent_context = "\n".join(
            item["content"] for item in history[-6:]
        )[-1800:]
        long_term_items = await __import__("asyncio").to_thread(
            main.retrieve_long_term_memory, owner_id, recent_context
        )
    except Exception as exc:
        print(f"Background job memory unavailable ({type(exc).__name__})")
        long_term_items = []

    # The live ADA-M chat uses the unrestricted base prompt for its normal
    # conversations; preserve that same policy in the background runtime.
    system_prompt = main.build_system_prompt(
        "livre", task, long_term_items, payload.response_length
    )
    if main.is_file_creation_request(task) or main.is_file_download_followup(task, history):
        system_prompt += "\n\n" + main.FILE_TOOL_INSTRUCTION
    system_prompt += "\n\n" + main.AGENT_TOOLS_SPEC
    if payload.web_search:
        system_prompt += "\n\nPESQUISA NA WEB SOLICITADA: use web_search e web_fetch para verificar informações atuais antes de responder. Não invente fontes nem resultados."
    system_prompt += (
        "\n\nEXECUÇÃO EM SEGUNDO PLANO: não há uma conexão de chat ativa para transmitir "
        "imagens. Não tente gerar imagens nem afirme que uma imagem foi entregue. "
        "Use somente ferramentas registradas no runtime de background."
    )
    messages = [{"role": "system", "content": system_prompt}, *history]
    state = {
        "messages": messages,
        "conversation_id": payload.conversation_id or "default",
        "response_length": payload.response_length,
        "mode": payload.mode,
        "sources": [],
        "fetched_urls": [],
        "events": [],
        "generated_files": [],
        "step_count": 0,
        "terminal_calls_total": 0,
        "terminal_calls_this_run": 0,
        "pending_tool": None,
        "resume": False,
        "dev_agent_project_id": payload.dev_agent_project_id,
    }
    job_id = await __import__("asyncio").to_thread(
        enqueue_job, owner_id, task, state
    )
    return {
        "id": job_id,
        "status": "queued",
        "message": "Tarefa adicionada à fila persistente da ADA-M.",
    }


@router.get("/api/agent/jobs/{job_id}")
async def get_agent_job_api(job_id: str, request: Request) -> dict[str, Any]:
    require_chat_access(request)
    owner_id = _owner_id(request)
    job = await __import__("asyncio").to_thread(get_job, owner_id, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Tarefa não encontrada.")
    state = job.get("state") or {}
    return {
        "id": job["id"],
        "task": job["task"],
        "status": job["status"],
        "created_at": job.get("created_at"),
        "updated_at": job.get("updated_at"),
        "attempts": job.get("attempts", 0),
        "events": state.get("events", [])[-80:],
        "reply": state.get("reply"),
        "model": state.get("model"),
        "generated_files": state.get("generated_files", [])[-30:],
        "pause_reason": state.get("pause_reason"),
        "checkpoint_note": state.get("checkpoint_note"),
        "pending_tool": state.get("pending_tool"),
    }


@router.post("/api/agent/jobs/{job_id}/cancel")
async def cancel_agent_job_api(job_id: str, request: Request) -> dict[str, Any]:
    require_chat_access(request)
    result = await __import__("asyncio").to_thread(
        request_job_cancellation, _owner_id(request), job_id
    )
    if result == "not_found_or_finished":
        raise HTTPException(status_code=404, detail="Tarefa ativa não encontrada.")
    return {"id": job_id, "result": result}


@router.post("/api/agent/jobs/{job_id}/resume", status_code=202)
async def resume_agent_job_api(job_id: str, request: Request) -> dict[str, Any]:
    require_chat_access(request)
    owner_id = _owner_id(request)
    job = await __import__("asyncio").to_thread(get_job, owner_id, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Tarefa não encontrada.")
    if job["status"] not in {"paused", "budget_exhausted"}:
        raise HTTPException(status_code=409, detail="Somente tarefas pausadas podem ser retomadas.")
    state = dict(job.get("state") or {})
    if state.get("pending_tool"):
        raise HTTPException(
            status_code=409,
            detail="A tarefa tem uma ferramenta com resultado incerto. Confirme o resultado antes de retomá-la.",
        )
    messages = list(state.get("messages") or [])
    messages.append({
        "role": "user",
        "content": (
            "Retome a tarefa pausada a partir do checkpoint salvo. Continue somente "
            "as etapas ainda não concluídas; não repita ações já confirmadas."
        ),
    })
    state["messages"] = messages
    state["resume"] = True
    state["pause_reason"] = ""
    state.pop("cancel_requested", None)
    requeued = await __import__("asyncio").to_thread(
        requeue_paused_job, owner_id, job_id, state
    )
    if not requeued:
        raise HTTPException(status_code=409, detail="A tarefa mudou de estado e não pôde ser retomada.")
    return {"id": job_id, "status": "queued"}


@router.post("/api/agent/jobs/{job_id}/reconcile", status_code=202)
async def reconcile_agent_job_api(
    job_id: str, payload: AgentJobReconcileRequest, request: Request
) -> dict[str, Any]:
    """Resume an uncertain side effect only after explicit owner reconciliation."""
    require_chat_access(request)
    owner_id = _owner_id(request)
    job = await __import__("asyncio").to_thread(get_job, owner_id, job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Tarefa não encontrada.")
    if job["status"] != "paused":
        raise HTTPException(status_code=409, detail="Somente tarefas pausadas podem ser reconciliadas.")
    state = dict(job.get("state") or {})
    pending = state.get("pending_tool")
    if not isinstance(pending, dict):
        raise HTTPException(status_code=409, detail="A tarefa não possui uma ação pendente para reconciliar.")

    tool_name = str(pending.get("name") or "ferramenta")
    if payload.outcome == "completed":
        instruction = (
            "O usuário verificou manualmente que a ação pendente da ferramenta "
            + tool_name
            + " FOI CONCLUÍDA. Não repita essa ação. Continue somente as etapas restantes. "
            "Confirmação do usuário: " + payload.details.strip()
        )
        ok = True
    else:
        instruction = (
            "O usuário verificou manualmente que a ação pendente da ferramenta "
            + tool_name
            + " NÃO FOI EXECUTADA. Se ainda for necessária para cumprir a tarefa, "
            "você pode executá-la uma vez e aguardar confirmação. "
            "Confirmação do usuário: " + payload.details.strip()
        )
        ok = False

    messages = list(state.get("messages") or [])
    messages.append({"role": "user", "content": instruction})
    state["messages"] = messages
    state["pending_tool"] = None
    state["resume"] = True
    state["pause_reason"] = ""
    pending_args = pending.get("args") if isinstance(pending.get("args"), dict) else {}
    state.setdefault("events", []).append({
        "tool": tool_name,
        "action": pending_args.get("action"),
        "ok": ok,
        "manual_reconciliation": True,
        "outcome": payload.outcome,
        "details": payload.details.strip(),
    })
    requeued = await __import__("asyncio").to_thread(
        requeue_paused_job, owner_id, job_id, state
    )
    if not requeued:
        raise HTTPException(status_code=409, detail="A tarefa mudou de estado e não pôde ser reconciliada.")
    return {"id": job_id, "status": "queued", "reconciled": payload.outcome}


@router.post("/api/agent/jobs/resume-latest", status_code=202)
async def resume_latest_agent_job_api(request: Request) -> dict[str, Any]:
    """Resume the latest queued/running/paused job for the authenticated owner."""
    require_chat_access(request)
    owner_id = _owner_id(request)
    pending = await __import__("asyncio").to_thread(get_pending_job, owner_id)
    if not pending:
        raise HTTPException(status_code=404, detail="Não há tarefa pausada ou ativa para retomar.")
    job_id = str(pending["id"])
    status = str(pending["status"])
    if status in {"queued", "running"}:
        return {"id": job_id, "status": status}
    state = dict(pending.get("state") or {})
    if state.get("pending_tool"):
        raise HTTPException(
            status_code=409,
            detail="A última tarefa parou durante uma ferramenta. Verifique a ação pendente e reconcilie o resultado antes de continuar.",
        )
    messages = list(state.get("messages") or [])
    messages.append({
        "role": "user",
        "content": (
            "Retome a tarefa pausada a partir do checkpoint salvo. Continue somente "
            "as etapas ainda não concluídas; não repita ações já confirmadas."
        ),
    })
    state["messages"] = messages
    state["resume"] = True
    state["pause_reason"] = ""
    requeued = await __import__("asyncio").to_thread(
        requeue_paused_job, owner_id, job_id, state
    )
    if not requeued:
        raise HTTPException(status_code=409, detail="A tarefa mudou de estado e não pôde ser retomada.")
    return {"id": job_id, "status": "queued"}
