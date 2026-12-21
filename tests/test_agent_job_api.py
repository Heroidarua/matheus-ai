import pytest
from pydantic import ValidationError

from app.agent_job_api import (
    AgentJobCreateRequest,
    AgentJobReconcileRequest,
    router,
)


def test_background_job_request_validates_owner_scoped_project_and_history():
    request = AgentJobCreateRequest(
        task="Analise o projeto",
        conversation_id="12345678-1234-1234-1234-123456789abc",
        mode="agente",
        response_length="detalhada",
        dev_agent_project_id="a" * 32,
        messages=[{"role": "user", "content": "Analise o projeto"}],
    )
    assert request.task == "Analise o projeto"
    assert request.dev_agent_project_id == "a" * 32


def test_background_job_request_rejects_invalid_project_id():
    with pytest.raises(ValidationError):
        AgentJobCreateRequest(
            task="Analise",
            dev_agent_project_id="../etc/passwd",
        )


def test_uncertain_action_reconciliation_requires_explicit_outcome_and_details():
    request = AgentJobReconcileRequest(
        outcome="completed",
        details="Verifiquei manualmente no destino.",
    )
    assert request.outcome == "completed"
    with pytest.raises(ValidationError):
        AgentJobReconcileRequest(outcome="maybe", details="ok")


def test_background_job_api_exposes_enqueue_status_cancel_resume_and_reconcile():
    paths = {(route.path, method) for route in router.routes for method in route.methods}
    assert ("/api/agent/jobs", "POST") in paths
    assert ("/api/agent/jobs/{job_id}", "GET") in paths
    assert ("/api/agent/jobs/{job_id}/cancel", "POST") in paths
    assert ("/api/agent/jobs/{job_id}/resume", "POST") in paths
    assert ("/api/agent/jobs/resume-latest", "POST") in paths
    assert ("/api/agent/jobs/{job_id}/reconcile", "POST") in paths
