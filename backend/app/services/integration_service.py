"""集成网关共享服务（Phase 1b Task 1）。

§1.1 统一线上字节与复合游标契约：HTTP 守卫量完整成功包络（与 Starlette
`JSONResponse` 实际 compact 字节完全一致），MCP 文本结果沿用同一 24,576 B
预算；`cursor_for` 必填，不保留 id-only 回退。

本模块同时提供端点 #4 的任务读模型 `get_task_status()`：Redis
`audit:task:{task_id}` 优先，键缺失/Redis 不可用时降级 `AuditSession`
持久化推导；两条路径都必须先做报告级权限校验。
"""

import base64
import binascii
import json
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.services.integration_http import integration_ok

from ..core.data_access import require_report_access
from ..models.models import AuditSession, User
from ..routers import tasks as task_store
from ..schemas.integration import IntegrationTaskStatusResult

MAX_PAYLOAD_BYTES = 24_576


def compact_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, separators=(",", ":"),
    ).encode("utf-8")


def integration_response_size(result: dict[str, Any]) -> int:
    return len(JSONResponse(content=integration_ok(result)).body)


def mcp_text_size(result: dict[str, Any]) -> int:
    return len(compact_json_bytes(result))


def _utc(value: datetime) -> datetime:
    return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


def encode_cursor(created_at: datetime, row_id: uuid.UUID | str) -> str:
    raw = compact_json_bytes([_utc(created_at).isoformat(), str(row_id)])
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_cursor(cursor: str) -> tuple[datetime, uuid.UUID]:
    try:
        created_raw, id_raw = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        return _utc(datetime.fromisoformat(created_raw)), uuid.UUID(id_raw)
    except (ValueError, TypeError, UnicodeError, binascii.Error) as exc:
        raise ValueError("INVALID_CURSOR") from exc


def cap_paginated_payload(
    items: list[dict[str, Any]],
    *,
    total: int,
    next_cursor: str | None,
    cursor_for: Callable[[dict[str, Any]], str],
    max_bytes: int = MAX_PAYLOAD_BYTES,
) -> dict[str, Any]:
    kept = list(items)
    while True:
        truncated = len(kept) < len(items)
        cursor = str(cursor_for(kept[-1])) if truncated and kept else next_cursor
        payload = {
            "items": kept,
            "total": total,
            "next_cursor": cursor,
            "truncated": truncated,
        }
        if integration_response_size(payload) <= max_bytes:
            return payload
        if len(kept) <= 1:
            raise ValueError("single integration response exceeds 24576 bytes")
        kept.pop()


# ---------------------------------------------------------------------------
# 端点 #4：任务状态读模型
# ---------------------------------------------------------------------------

# 持久化降级：AuditSession.completed_at 或 Report.status 命中 → completed
_DB_COMPLETED_STATUSES = frozenset({"待复核", "已完成", "审核完成"})
# 持久化降级：仍处于提取/审核流程 → running
_DB_RUNNING_STATUSES = frozenset({"待提取", "审核中"})

POLL_HINT_SECONDS = 2


def _task_not_found() -> HTTPException:
    return HTTPException(
        status_code=404,
        detail={"code": "TASK_NOT_FOUND", "message": "任务不存在"},
    )


def _audit_session_by_task_id(db: Session, task_id: str) -> AuditSession | None:
    """降级查询：Phase 1a 起 task_id 与 AuditSession 主键绑定。"""
    try:
        session_uuid = uuid.UUID(str(task_id))
    except (ValueError, TypeError, AttributeError):
        return None
    return db.query(AuditSession).filter(AuditSession.id == session_uuid).first()


def _task_progress_pct(task: dict[str, Any]) -> int:
    # 标准模式成功会停在 llm_review=0.8，completed 必须固定 100。
    if task.get("status") == "completed":
        return 100
    stages = task.get("stages") or []
    if not stages:
        return 0
    try:
        progress = float(stages[-1].get("progress") or 0)
    except (TypeError, ValueError):
        return 0
    return max(0, min(100, round(progress * 100)))


def _redis_task_result(
    db: Session, user: User, task_id: str, task: dict[str, Any]
) -> dict[str, Any]:
    """Redis 命中路径：先确认报告归属（403/404 先于任何状态字段返回）。"""
    report_id = task.get("report_id")
    if not report_id:
        # Redis 键被淘汰后重建的条目可能丢失归属，按 AuditSession 主键兜底定位。
        session = _audit_session_by_task_id(db, task_id)
        if session is None:
            raise _task_not_found()
        report_id = session.report_id
    require_report_access(db, user, report_id)
    return IntegrationTaskStatusResult(
        task_id=str(task.get("task_id") or task_id),
        report_id=str(report_id),
        state=str(task.get("status") or "running"),
        current_stage=task.get("current_stage"),
        progress_pct=_task_progress_pct(task),
        issues_found=int(task.get("issues_found") or 0),
        error=task.get("error"),
        poll_hint_sec=POLL_HINT_SECONDS,
    ).model_dump()


def _persisted_task_result(
    db: Session, user: User, task_id: str
) -> dict[str, Any]:
    """Redis 缺失降级路径：AuditSession + Report.status 推导持久化状态。"""
    session = _audit_session_by_task_id(db, task_id)
    if session is None:
        raise _task_not_found()
    # 先校验归属：缺失 Redis 与无权限必须分别走降级和 403，不能混为同一路径。
    report = require_report_access(db, user, session.report_id)
    if session.completed_at is not None or report.status in _DB_COMPLETED_STATUSES:
        state, progress_pct = "completed", 100
    elif report.status in _DB_RUNNING_STATUSES:
        state, progress_pct = "running", 0
    else:
        state, progress_pct = "pending", 0
    return IntegrationTaskStatusResult(
        task_id=str(session.id),
        report_id=str(session.report_id),
        state=state,
        current_stage="done" if state == "completed" else None,
        progress_pct=progress_pct,
        issues_found=0,
        error=None,
        poll_hint_sec=POLL_HINT_SECONDS,
    ).model_dump()


def get_task_status(db: Session, user: User, task_id: str) -> dict[str, Any]:
    """端点 #4 读模型：Redis `audit:task:{task_id}` 优先，缺失时降级 AuditSession。

    Redis 载荷字段 `"status"` 映射为 API `"state"`；跨基金读取与 Redis 缺失
    是两条独立路径（403 FORBIDDEN_FUND vs 持久化推导），不得互相掩盖。
    """
    task = task_store._load(task_id)
    if task:
        return _redis_task_result(db, user, task_id, task)
    return _persisted_task_result(db, user, task_id)
