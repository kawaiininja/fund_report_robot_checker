"""Prometheus text metrics endpoint (admin only)."""

from fastapi import APIRouter, Depends, Response

from ..core.circuit_breaker import get_audit_breaker, get_chat_breaker
from ..core.metrics import render_prometheus
from ..core.security import require_role
from ..models.models import User

router = APIRouter()


@router.get("/metrics")
def metrics(_current_user: User = Depends(require_role("admin"))):
    get_audit_breaker()  # ensure llm_audit_circuit_state gauge is registered
    get_chat_breaker()  # ensure llm_chat_circuit_state gauge is registered
    return Response(
        content=render_prometheus(),
        media_type="text/plain; version=0.0.4; charset=utf-8",
    )
