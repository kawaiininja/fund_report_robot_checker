"""集成网关共享服务（Phase 1b Task 1/2）。

§1.1 统一线上字节与复合游标契约：HTTP 守卫量完整成功包络（与 Starlette
`JSONResponse` 实际 compact 字节完全一致），MCP 文本结果沿用同一 24,576 B
预算；`cursor_for` 必填，不保留 id-only 回退。

本模块同时提供端点 #4 的任务读模型 `get_task_status()`：Redis
`audit:task:{task_id}` 优先，键缺失/Redis 不可用时降级 `AuditSession`
持久化推导；两条路径都必须先做报告级权限校验。

Phase 1b Task 2 追加端点 #2 的上传实现 `upload_and_audit_stream()` /
`upload_and_audit()`：流式哈希 + 数据库持久幂等 + 非阻塞单飞调度
（单飞实现本体在 `integration_idempotency.py`，本模块不复制其状态）。

Phase 1b Task 3 追加端点 #5/#6：`list_reports()` 走 `filter_reports_query()`
实时白名单 + `(created_at, id)` 复合游标 + §1.1 包络守卫；`get_report_summary()`
第一条数据访问语句必须是 `require_report_access()`（B-1）。

Phase 1b Task 4 追加端点 #7/#8/#9：`get_sections()`（目录/正文切片委托
`integration_sections`）、`query_issues()`（报告级 403 → `filter_issues_query`
第二道过滤 + `(created_at, id)` 复合游标）、`get_ufa_summary()`（锚定最新
`UFAExtractionRun` 的确定性摘要）。三个入口的第一条数据访问同样必须是
`require_report_access()`。

Phase 1b Task 5 扩展端点 #1 健康字段（`build_integration_health`），并追加
#10 确定性证据包（`get_evidence_pack`）、#12 每日简报（`get_daily_brief`）；
#13 confirmed 记忆导出位于 `memory_service.export_confirmed_memories()`。

Phase 1b Task 6 把端点 #3 的重跑逻辑从 `routers/integration.py` 抽为
`trigger_audit()`，供 HTTP #3 与 MCP `trigger_audit` 共用（保留 FR-I3 孤儿
session 清理与 `audit_logs` 记录）。
"""

import asyncio
import base64
import binascii
import hashlib
import json
import logging
import re
import uuid
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable

from fastapi import HTTPException, UploadFile
from fastapi.responses import JSONResponse
from sqlalchemy import and_, func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, contains_eager, defer, joinedload

from app.services.integration_http import integration_ok

from ..core.config import settings
from ..core.data_access import (
    allowed_fund_codes_for,
    filter_issues_query,
    filter_reports_query,
    require_fund_code_access,
    require_report_access,
)
from ..core.file_safety import ensure_upload_root, max_upload_bytes, save_upload_file
from ..core.security import assert_force_rerun_allowed
from ..models.models import (
    AuditIssue,
    AuditSession,
    Fund,
    IntegrationUploadIdempotency,
    Report,
    UFAExtractionRun,
    UFAReconciliationResult,
    UFAReconciliationRun,
    User,
)
from ..routers import tasks as task_store
from ..schemas.integration import IntegrationTaskStatusResult
from . import audit_pipeline, integration_idempotency, integration_sections, memory_service
from .audit_logger import log_action
from .audit_metrics import compute_recent_audit_quality
from .disclosure_service import current_disclosure_window
from .integration_urls import build_workbench_url
from .issue_triage_service import assemble_evidence_pack, assemble_recon_only_pack
from .report_helpers import (
    REPORT_TYPE_GROUPS,
    parse_upload_filename,
    validate_upload_report_type,
)

logger = logging.getLogger(__name__)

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


def encode_memory_cursor(updated_at: str, name: str) -> str:
    raw = compact_json_bytes([str(updated_at), str(name)])
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def decode_memory_cursor(cursor: str) -> tuple[str, str]:
    try:
        decoded = json.loads(base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4)))
        if (
            not isinstance(decoded, list)
            or len(decoded) != 2
            or not isinstance(decoded[0], str)
            or not isinstance(decoded[1], str)
            or not decoded[1]
        ):
            raise ValueError("INVALID_CURSOR")
        return decoded[0], decoded[1]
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


_STAGE_PROGRESS_RANGES: dict[str, tuple[int, int]] = {
    "init": (0, 5),
    "info_extract": (5, 35),
    "doc_parse": (5, 15),
    "preprocess": (15, 25),
    "doc_extract": (25, 45),
    "llm_extraction": (45, 55),
    "content_extraction": (55, 65),
    "parallel_audit": (65, 88),
    "llm_review": (88, 99),
}


def _bound_task_error(error: str | None) -> str | None:
    if not error:
        return None
    return integration_idempotency._truncate_pipeline_error(error)


def _task_progress_pct(task: dict[str, Any]) -> int:
    status = task.get("status")
    if status == "completed":
        return 100
    if status == "failed":
        return 0
    stages = task.get("stages") or []
    if not stages:
        return 0
    best = 0
    for stage in stages:
        if not isinstance(stage, dict):
            continue
        name = str(stage.get("name") or "")
        try:
            raw_p = float(stage.get("progress") or 0)
        except (TypeError, ValueError):
            raw_p = 0.0
        clamped = max(0.0, min(1.0, raw_p))
        bounds = _STAGE_PROGRESS_RANGES.get(name)
        pct = (
            bounds[0] + (bounds[1] - bounds[0]) * clamped
            if bounds is not None
            else clamped * 99
        )
        best = max(best, round(pct))
    return max(0, min(99, best))


def _redis_task_result(
    db: Session, user: User, task_id: str, task: dict[str, Any]
) -> dict[str, Any]:
    """Redis 命中路径：先确认报告归属（403/404 先于任何状态字段返回）。"""
    session = None
    report_id = task.get("report_id")
    if not report_id:
        # Redis 键被淘汰后重建的条目可能丢失归属，按 AuditSession 主键兜底定位。
        session = _audit_session_by_task_id(db, task_id)
        if session is None:
            raise _task_not_found()
        report_id = session.report_id
    require_report_access(db, user, report_id)
    if session is None:
        session = _audit_session_by_task_id(db, task_id)
    if session is not None and session.completed_at is not None:
        return IntegrationTaskStatusResult(
            task_id=str(task.get("task_id") or session.id),
            report_id=str(report_id),
            state="completed",
            current_stage="done",
            progress_pct=100,
            issues_found=int(task.get("issues_found") or 0),
            error=None,
            poll_hint_sec=POLL_HINT_SECONDS,
        ).model_dump()
    if (
        session is not None
        and session.completed_at is None
        and (session.pipeline_failed_at is not None or session.pipeline_error)
    ):
        return IntegrationTaskStatusResult(
            task_id=str(task.get("task_id") or session.id),
            report_id=str(report_id),
            state="failed",
            current_stage=task.get("current_stage"),
            progress_pct=0,
            issues_found=int(task.get("issues_found") or 0),
            error=_bound_task_error(session.pipeline_error or task.get("error") or "审核流水线执行失败"),
            poll_hint_sec=POLL_HINT_SECONDS,
        ).model_dump()
    return IntegrationTaskStatusResult(
        task_id=str(task.get("task_id") or task_id),
        report_id=str(report_id),
        state=str(task.get("status") or "running"),
        current_stage=task.get("current_stage"),
        progress_pct=_task_progress_pct(task),
        issues_found=int(task.get("issues_found") or 0),
        error=_bound_task_error(task.get("error")),
        poll_hint_sec=POLL_HINT_SECONDS,
    ).model_dump()


def _persisted_task_result(
    db: Session, user: User, task_id: str
) -> dict[str, Any]:
    """Redis 缺失降级路径：AuditSession（含持久失败终态）+ Report.status 推导。"""
    session = _audit_session_by_task_id(db, task_id)
    if session is None:
        raise _task_not_found()
    # 先校验归属：缺失 Redis 与无权限必须分别走降级和 403，不能混为同一路径。
    report = require_report_access(db, user, session.report_id)
    error: str | None = None
    if session.completed_at is not None:
        state, progress_pct = "completed", 100
    elif session.pipeline_failed_at is not None or session.pipeline_error:
        state, progress_pct = "failed", 0
        error = _bound_task_error(session.pipeline_error or "审核流水线执行失败")
    elif report.status in _DB_COMPLETED_STATUSES:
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
        error=error,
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


# ---------------------------------------------------------------------------
# 端点 #2：数据库幂等上传与真实异步审核
# ---------------------------------------------------------------------------

# 1 MiB 分块流式读 + SHA-256；累计 > 上限直接 413，绝不一次性读入内存。
_UPLOAD_CHUNK_BYTES = 1024 * 1024
_DEFAULT_UPLOAD_FILE_BYTES = max_upload_bytes()
_MAX_UPLOAD_FILE_BYTES = _DEFAULT_UPLOAD_FILE_BYTES
_UPLOAD_MAGIC = {"pdf": b"%PDF-", "docx": b"PK\x03\x04"}
_IDEMPOTENCY_KEY_MAX_LENGTH = 128


def _upload_max_bytes() -> int:
    if _MAX_UPLOAD_FILE_BYTES != _DEFAULT_UPLOAD_FILE_BYTES:
        return _MAX_UPLOAD_FILE_BYTES
    return max_upload_bytes()


def _upload_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _remove_uploaded_file(dest: Path | None) -> None:
    if dest is None:
        return
    try:
        dest.unlink(missing_ok=True)
    except OSError:
        pass


async def _scan_and_hash_upload(upload: UploadFile) -> tuple[str, str]:
    """后缀 + 魔术字节 + 1 MiB 流式大小门禁，返回 (ext, sha256 hex)。"""
    filename = upload.filename or ""
    ext = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""
    magic = _UPLOAD_MAGIC.get(ext)
    if magic is None:
        raise _upload_error(
            415, "UNSUPPORTED_FILE_TYPE", "仅支持 .docx / .pdf 报告文件"
        )

    sha = hashlib.sha256()
    total = 0
    head_checked = False
    while True:
        chunk = await upload.read(_UPLOAD_CHUNK_BYTES)
        if not chunk:
            break
        if not head_checked:
            if not chunk.startswith(magic):
                raise _upload_error(
                    415, "UNSUPPORTED_FILE_TYPE",
                    "文件内容与扩展名不匹配（魔术字节校验失败）",
                )
            head_checked = True
        total += len(chunk)
        if total > _upload_max_bytes():
            raise _upload_error(
                413, "FILE_TOO_LARGE", "文件大小超过上传限制"
            )
        sha.update(chunk)
    if not head_checked:
        raise _upload_error(415, "UNSUPPORTED_FILE_TYPE", "文件内容为空")
    await upload.seek(0)
    return ext, sha.hexdigest()


def _upload_result(
    report: Report, task_id: uuid.UUID, *, idempotency_persisted: bool,
) -> dict[str, Any]:
    return {
        "report_id": str(report.id),
        "task_id": str(task_id),
        "state": report.status,
        "workbench_url": build_workbench_url(report.id),
        "idempotency_persisted": idempotency_persisted,
    }


def _compensate_upload(
    db: Session,
    report_id: uuid.UUID,
    session_id: uuid.UUID,
    dest: Path | None,
) -> None:
    """首次建档调度失败补偿：删除本次幂等行 / 会话 / 报告与已落盘文件。

    仅限首次创建请求；重试或 resume 调度失败必须保留既有行（客户端已知 ID）。
    """
    try:
        db.rollback()
        db.query(IntegrationUploadIdempotency).filter(
            IntegrationUploadIdempotency.report_id == report_id,
        ).delete(synchronize_session=False)
        db.query(AuditSession).filter(
            AuditSession.id == session_id,
        ).delete(synchronize_session=False)
        db.query(Report).filter(
            Report.id == report_id,
        ).delete(synchronize_session=False)
        db.commit()
    except Exception:  # noqa: BLE001 — 补偿 best-effort，失败由启动恢复接管
        db.rollback()
    _remove_uploaded_file(dest)


def _schedule_singleflight_response(
    db: Session,
    report: Report,
    task_id: uuid.UUID,
    *,
    replay: bool,
    compensate_dest: Path | None = None,
) -> dict[str, Any]:
    """有幂等行的统一调度路径：同进程去重 + 跨进程行锁单飞由 idempotency 模块负责。"""
    try:
        integration_idempotency.schedule_idempotent_pipeline(str(report.id))
    except Exception as exc:
        if not replay:
            _compensate_upload(db, report.id, task_id, compensate_dest)
        raise _upload_error(
            500, "SCHEDULE_FAILED", "提取任务调度失败"
        ) from exc
    return _upload_result(report, task_id, idempotency_persisted=True)


def schedule_extraction_pipeline(
    task_id: str,
    report_id: str,
    *,
    session_id: str | None = None,
    operator_id: str | None = None,
    lease: Any | None = None,
) -> asyncio.Task[None]:
    """仅用于无 key 上传：把提取流水线挂到当前运行的事件循环（须在 async 上下文调用）。

    `lease` 由请求路径取得，本协程负责释放；强引用与异常消费统一走
    `integration_idempotency`（N-8 单一归属）。
    """
    from .extraction_pipeline import run_extraction_pipeline

    async def _run() -> None:
        try:
            if lease is not None and getattr(lease, "holds_slot", False):
                await run_extraction_pipeline(
                    task_id=task_id, report_id=report_id,
                    session_id=session_id, operator_id=operator_id,
                )
            else:
                async with integration_idempotency._PIPELINE_SLOT_SEMAPHORE:
                    await run_extraction_pipeline(
                        task_id=task_id, report_id=report_id,
                        session_id=session_id, operator_id=operator_id,
                    )
        except asyncio.CancelledError:
            raise
        except BaseException as exc:
            integration_idempotency._consume_pipeline_exception(
                report_id, exc, task_id=task_id,
            )
        finally:
            if lease is not None:
                lease.release()

    return integration_idempotency.spawn_background_task(_run())


def _schedule_unkeyed_response(
    db: Session,
    user: User,
    report: Report,
    task_id: uuid.UUID,
    dest: Path,
) -> dict[str, Any]:
    try:
        lease = integration_idempotency.acquire_execution_lease(
            str(report.id), bind=db.get_bind(),
        )
    except BaseException:
        _compensate_upload(db, report.id, task_id, dest)
        raise
    try:
        schedule_extraction_pipeline(
            task_id=str(task_id),
            report_id=str(report.id),
            session_id=str(task_id),
            operator_id=str(user.id),
            lease=lease,
        )
    except Exception as exc:
        lease.release()
        _compensate_upload(db, report.id, task_id, dest)
        raise _upload_error(
            500, "SCHEDULE_FAILED", "提取任务调度失败"
        ) from exc
    except BaseException:
        lease.release()
        _compensate_upload(db, report.id, task_id, dest)
        raise
    return _upload_result(report, task_id, idempotency_persisted=False)


async def upload_and_audit_stream(
    db: Session,
    user: User,
    *,
    upload: UploadFile,
    idempotency_key: str | None = None,
    fund_code: str | None = None,
    report_type: str | None = None,
    period_end: str | None = None,
) -> dict[str, Any]:
    """端点 #2 核心：流式校验/哈希 → 校验基金与期末 → 持久身份 → 单飞调度。

    无 key（或空白 key）完全不查询/写入幂等表，也不以 `"None"` 作为键。
    """
    key = (idempotency_key or "").strip() or None
    if key is not None and len(key) > _IDEMPOTENCY_KEY_MAX_LENGTH:
        raise _upload_error(
            422, "INVALID_IDEMPOTENCY_KEY", "idempotency_key 最长 128 字符"
        )

    filename = upload.filename or ""
    parsed = parse_upload_filename(filename)
    resolved_fund_code = fund_code or parsed.get("fund_code")
    resolved_report_type = report_type or parsed.get("report_type")
    resolved_period_end = period_end or parsed.get("period_end")

    ext, file_sha256 = await _scan_and_hash_upload(upload)

    if not resolved_fund_code:
        raise _upload_error(
            422, "FUND_REQUIRED", "缺少有效的 fund_code，且无法从文件名推断"
        )
    fund = db.query(Fund).filter(Fund.code == resolved_fund_code).first()
    if fund is None:
        raise _upload_error(
            422, "FUND_REQUIRED", "缺少有效的 fund_code，且无法从文件名推断"
        )
    require_fund_code_access(user, fund.code)

    if not resolved_report_type:
        raise _upload_error(422, "REPORT_TYPE_REQUIRED", "缺少 report_type")
    try:
        resolved_report_type = validate_upload_report_type(resolved_report_type)
    except ValueError:
        raise _upload_error(
            422,
            "INVALID_REPORT_TYPE",
            "不支持的 report_type（支持 annual/semi/quarterly/q1-q4/年报/半年报/中报/季报/一~四季报，最长 20 字符）",
        ) from None
    if not resolved_period_end:
        raise _upload_error(
            422, "PERIOD_END_REQUIRED", "缺少 period_end（YYYY-MM-DD）"
        )
    try:
        period_date = date.fromisoformat(str(resolved_period_end))
    except ValueError:
        raise _upload_error(
            422, "INVALID_PERIOD_END", "period_end 必须为 YYYY-MM-DD"
        ) from None

    # 同 key 重放：查询数据库身份（先做 require_report_access，白名单收缩即时生效）。
    if key is not None:
        existing = integration_idempotency.find_idempotent_upload(
            db, user_id=user.id, key=key, file_sha256=file_sha256,
        )
        if existing is not None:
            existing_report = require_report_access(db, user, str(existing.report_id))
            return _schedule_singleflight_response(
                db, existing_report, existing.task_id, replay=True,
            )

    stored_name = f"{uuid.uuid4()}.{ext}"
    dest = ensure_upload_root() / stored_name
    save_upload_file(upload, dest)

    report_id = uuid.uuid4()
    session_id = uuid.uuid4()
    try:
        report = Report(
            id=report_id,
            fund_id=fund.id,
            report_type=resolved_report_type,
            period_end=period_date,
            version="初稿",
            file_url=f"/uploads/{stored_name}",
            status="待提取",
        )
        session = AuditSession(id=session_id, report_id=report_id, operator=user.id)
        db.add_all([report, session])
        # 显式 flush 保证身份父行先于幂等行落库（幂等模型无 relationship，
        # UOW 不保证跨 mapper 的 FK 依赖顺序）。
        db.flush()
        if key is not None:
            db.add(IntegrationUploadIdempotency(
                user_id=user.id,
                idempotency_key=key,
                file_sha256=file_sha256,
                report_id=report_id,
                task_id=session_id,
                dispatch_state="pending",
            ))
        log_action(
            db,
            user_id=user.id,
            action="integration_upload_and_audit",
            target_type="report",
            target_id=str(report_id),
            new_value={
                "fund_code": fund.code,
                "report_type": resolved_report_type,
                "period_end": str(period_date),
                "file_format": ext,
                "idempotency_persisted": key is not None,
            },
        )
        db.commit()
    except IntegrityError:
        # 并发首提竞态：回滚后按 (user_id, key) 复读并走同 hash 重放，绝不二次建档。
        logger.warning(
            "集成上传建账唯一冲突（按幂等键复读）report_id=%s", report_id,
            exc_info=True,
        )
        db.rollback()
        _remove_uploaded_file(dest)
        if key is None:
            raise _upload_error(500, "UPLOAD_FAILED", "上传失败，请重试") from None
        existing = integration_idempotency.find_idempotent_upload(
            db, user_id=user.id, key=key, file_sha256=file_sha256,
        )
        if existing is None:
            raise _upload_error(500, "UPLOAD_FAILED", "上传失败，请重试") from None
        existing_report = require_report_access(db, user, str(existing.report_id))
        return _schedule_singleflight_response(
            db, existing_report, existing.task_id, replay=True,
        )
    except BaseException:
        db.rollback()
        _remove_uploaded_file(dest)
        raise

    if key is not None:
        return _schedule_singleflight_response(
            db, report, session_id, replay=False, compensate_dest=dest,
        )
    return _schedule_unkeyed_response(db, user, report, session_id, dest)


async def upload_and_audit(
    db: Session,
    user: User,
    *,
    upload: UploadFile,
    idempotency_key: str | None = None,
    fund_code: str | None = None,
    report_type: str | None = None,
    period_end: str | None = None,
) -> dict[str, Any]:
    """端点 #2 路由入口（必须 async：调度协程要挂在运行中的事件循环）。"""
    return await upload_and_audit_stream(
        db,
        user,
        upload=upload,
        idempotency_key=idempotency_key,
        fund_code=fund_code,
        report_type=report_type,
        period_end=period_end,
    )


# ---------------------------------------------------------------------------
# 端点 #3：触发重跑纯规则审核（HTTP #3 与 MCP trigger_audit 共用）
# ---------------------------------------------------------------------------


def trigger_audit(
    db: Session,
    current_user: User,
    report_id: str | uuid.UUID,
    *,
    force_rerun: bool = False,
    api_key: Any | None = None,
    ip_address: str | None = None,
    user_agent: str | None = None,
    init_task_fn: Callable[..., Any] | None = None,
    fail_task_fn: Callable[..., Any] | None = None,
) -> dict[str, Any]:
    """触发重跑纯规则审核（默认 Scoped Diff，force_rerun 仅限 rule_admin+）。

    - 先做 `assert_force_rerun_allowed`（403 FORCE_RERUN_FORBIDDEN）与报告级
      `require_report_access`（403 FORBIDDEN_FUND / 404），再做「审核中」冲突
      保护（409 AUDIT_IN_PROGRESS）；
    - 报告级执行租约门禁（409 REPORT_BUSY）：`force_rerun` 只绕过 status 门禁，
      绝不绕过在途执行互斥；租约在改任何状态之前取得，并纳入槽位上限；
    - task_id 与 AuditSession 主键绑定（Phase 1b 降级查询同一主键）；
    - FR-I3：调度失败时回退报告状态、删除未成功调度的孤儿 AuditSession、
      best-effort 写任务失败状态，再抛 500 SCHEDULE_FAILED，绝不残留活跃会话；
    - `audit_logs` 记录 `trigger_audit`（key_prefix/force_rerun/ip/user_agent）；
    - `init_task_fn` / `fail_task_fn` 缺省取 `routers.tasks` 模块属性；HTTP 路由
      传入自身模块级引用，以保持既有 Phase 1a 测试对
      `app.routers.integration.init_task/fail_task` 的 monkeypatch 契约。
    """
    # 破坏性 replace 重跑仅限 rule_admin 及以上（level >= 3）
    assert_force_rerun_allowed(current_user, force_rerun)
    report = require_report_access(db, current_user, report_id)

    # 延续 /api/reports/{id}/audit 的冲突保护
    if report.status == "审核中" and not force_rerun:
        raise HTTPException(
            status_code=409,
            detail={"code": "AUDIT_IN_PROGRESS", "message": "审核正在进行中"},
        )

    init_task = init_task_fn if init_task_fn is not None else task_store.init_task
    fail_task = fail_task_fn if fail_task_fn is not None else task_store.fail_task

    # 报告级租约门禁：force_rerun 只可绕过 status 门禁，绝不绕过在途执行互斥。
    # 必须在改任何状态之前取得，否则 409 会留下已置「审核中」的孤儿会话。
    lease = integration_idempotency.acquire_execution_lease(
        str(report.id), bind=db.get_bind(),
    )
    handed_off = False
    try:
        session = AuditSession(report_id=report.id, operator=current_user.id)
        db.add(session)
        db.flush()
        # task_id 与 AuditSession 主键绑定（Phase 1b 降级查询同一主键）
        task_id = str(session.id)

        report.status = "审核中"
        integration_idempotency.close_pending_idempotency_for_report(db, report.id)
        log_action(
            db,
            user_id=current_user.id,
            action="trigger_audit",
            target_type="report",
            target_id=str(report.id),
            new_value={
                "key_prefix": api_key.key_prefix if api_key is not None else None,
                "force_rerun": force_rerun,
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )
        db.commit()

        # best-effort：Redis 暂不可用时不得在已置「审核中」后返回 500 卡死报告；
        # pipeline 入口会以自己的 init_task(report_id=...) 兜底补写任务归属。
        try:
            init_task(task_id, report_id=str(report.id))
        except Exception:  # noqa: BLE001 — Redis 故障仅告警
            logger.warning(
                "集成重跑 init_task 失败（Redis 暂不可用），由 pipeline 兜底 task_id=%s",
                task_id, exc_info=True,
            )

        # 调度失败不得把报告卡死在「审核中」：best-effort 写任务失败状态后回退待审核，
        # 再抛 500 由调用方（HTTP IntegrationAPIRoute / MCP isError）包装为
        # SCHEDULE_FAILED。
        try:
            audit_pipeline.schedule_audit_pipeline(
                task_id=task_id,
                report_id=str(report.id),
                session_id=task_id,
                force_rerun=force_rerun,
                lease=lease,
            )
        except Exception as e:  # noqa: BLE001 — 任何调度异常都必须回退状态
            logger.error(
                "集成重跑调度失败，回退报告状态 task_id=%s report_id=%s",
                task_id, report.id, exc_info=True,
            )
            try:
                fail_task(task_id, str(e))
            except Exception:  # noqa: BLE001 — Redis 故障仅告警
                logger.warning(
                    "集成重跑 fail_task 写入失败（Redis 暂不可用）task_id=%s",
                    task_id, exc_info=True,
                )
            report.status = "待审核"
            db.delete(session)
            db.commit()
            raise HTTPException(
                status_code=500,
                detail={"code": "SCHEDULE_FAILED", "message": "审核任务调度失败"},
            ) from e
        handed_off = True
    finally:
        if not handed_off:
            lease.release()
    return {"report_id": str(report.id), "task_id": task_id, "state": "审核中"}


# ---------------------------------------------------------------------------
# 端点 #5/#6：报告列表与摘要
# ---------------------------------------------------------------------------

_ISSUE_LEVELS = frozenset({"danger", "warning", "info", "none"})
# 列表 issue_counts 与 issue_level 过滤统一口径：`已消除` 不计入活跃问题。
_ACTIVE_ISSUE_FILTER = AuditIssue.status != "已消除"


def _empty_issue_counts() -> dict[str, int]:
    return {"danger": 0, "warning": 0, "info": 0, "total": 0}


def _batch_active_issue_counts(
    db: Session, report_ids: list[uuid.UUID]
) -> dict[str, dict[str, int]]:
    """批量统计每份报告的活跃问题数（显式排除 `已消除`），避免 N+1。"""
    counts = {str(rid): _empty_issue_counts() for rid in report_ids}
    if not report_ids:
        return counts
    rows = (
        db.query(
            AuditIssue.report_id,
            AuditIssue.severity,
            func.count(AuditIssue.id),
        )
        .filter(AuditIssue.report_id.in_(report_ids), _ACTIVE_ISSUE_FILTER)
        .group_by(AuditIssue.report_id, AuditIssue.severity)
        .all()
    )
    for report_id, severity, count in rows:
        bucket = counts.setdefault(str(report_id), _empty_issue_counts())
        bucket[severity] = bucket.get(severity, 0) + int(count)
        bucket["total"] += int(count)
    return counts


def _report_item_cursor(item: dict[str, Any]) -> str:
    """列表项复合游标：由 (created_at, report_id) 生成，绝无 id-only 回退。

    列表项保持 JSON 可序列化（`created_at` 为 ISO 字符串）才能经
    `cap_paginated_payload` 以完整 HTTP 包络量字节；这里把字符串还原为
    datetime 后交给 `encode_cursor`，与 SQL 侧 UTC 归一语义一致。
    """
    created_at = item["created_at"]
    if isinstance(created_at, str):
        created_at = datetime.fromisoformat(created_at)
    return encode_cursor(created_at, item["report_id"])


def _report_list_item(
    report: Report, issue_counts: dict[str, int]
) -> dict[str, Any]:
    """端点 #5 列表项：不返回 raw_text/content_html/parsed_structure。"""
    return {
        "report_id": str(report.id),
        "fund_code": report.fund.code if report.fund else None,
        "report_type": report.report_type,
        "period_end": report.period_end.isoformat() if report.period_end else None,
        "status": report.status,
        "issue_counts": issue_counts,
        "created_at": report.created_at.isoformat() if report.created_at else None,
        "workbench_url": build_workbench_url(report.id),
    }


def list_reports(
    db: Session,
    current_user: User,
    *,
    fund_code: str | None = None,
    report_type: str | None = None,
    period: str | None = None,
    status: str | None = None,
    issue_level: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> dict[str, Any]:
    """端点 #5：实时白名单过滤 + 复合游标分页的瘦身报告列表。

    白名单外过滤沿用 `filter_reports_query()` 的空列表 200 语义（不是 403）；
    权限收缩在每次请求实时生效。
    """
    limit = max(1, min(100, int(limit or 20)))
    codes = allowed_fund_codes_for(current_user)
    query = filter_reports_query(db.query(Report), current_user)
    if fund_code:
        # 关联 EXISTS 精确过滤；禁止再次 .join(Fund, ...) 造成双 JOIN。
        query = query.filter(Report.fund.has(Fund.code == fund_code))
    if report_type:
        query = query.filter(
            Report.report_type.in_(REPORT_TYPE_GROUPS.get(report_type, [report_type]))
        )
    if period:
        if re.fullmatch(r"\d{4}", period):
            query = query.filter(func.extract("year", Report.period_end) == int(period))
        else:
            try:
                period_date = datetime.strptime(period, "%Y-%m-%d").date()
            except ValueError:
                pass  # 非法格式忽略该条件（与主列表一致）
            else:
                query = query.filter(Report.period_end == period_date)
    if status:
        statuses = [s.strip() for s in status.split(",") if s.strip()]
        if len(statuses) == 1:
            query = query.filter(Report.status == statuses[0])
        elif statuses:
            query = query.filter(Report.status.in_(statuses))
    if issue_level in _ISSUE_LEVELS:
        active_issue_stmt = (
            select(AuditIssue.id)
            .where(
                AuditIssue.report_id == Report.id,
                _ACTIVE_ISSUE_FILTER,
            )
            .correlate(Report)
        )
        if issue_level == "none":
            query = query.filter(~active_issue_stmt.exists())
        else:
            query = query.filter(
                active_issue_stmt.where(AuditIssue.severity == issue_level).exists()
            )
    cursor_filter = None
    if cursor:
        try:
            cursor_dt, cursor_id = decode_cursor(cursor)
        except ValueError:
            raise HTTPException(
                status_code=422,
                detail={"code": "INVALID_CURSOR", "message": "分页游标无效"},
            ) from None
        # decode_cursor 已把时间归一到 UTC aware；比较前不在 SQL 中混算时区。
        cursor_filter = or_(
            Report.created_at < cursor_dt,
            and_(Report.created_at == cursor_dt, Report.id < cursor_id),
        )

    # total 是筛选口径的总量，与游标位置无关（翻页时客户端看到的总数稳定）。
    # 用 with_entities 直接 COUNT(report.id)，避免 Query.count() 的包子查询
    # 把 raw_text/content_html/parsed_structure 大列也选进子查询。
    total = int(query.with_entities(func.count(Report.id)).scalar() or 0)
    if cursor_filter is not None:
        query = query.filter(cursor_filter)
    # N-4：非空白名单时 filter_reports_query 已 join Fund，contains_eager 复用该
    # JOIN；None 与 [] 均未 join，必须回退 joinedload 以免笛卡尔积。
    fund_load_opt = contains_eager(Report.fund) if codes else joinedload(Report.fund)
    rows = (
        query.options(
            fund_load_opt,
            defer(Report.raw_text),
            defer(Report.content_html),
            defer(Report.parsed_structure),
        )
        .order_by(Report.created_at.desc(), Report.id.desc())
        .limit(limit + 1)
        .all()
    )
    page_rows = rows[:limit]
    counts_by_report = _batch_active_issue_counts(db, [row.id for row in page_rows])
    items = [
        _report_list_item(row, counts_by_report[str(row.id)]) for row in page_rows
    ]
    next_cursor = _report_item_cursor(items[-1]) if len(rows) > limit else None
    try:
        return cap_paginated_payload(
            items,
            total=total,
            next_cursor=next_cursor,
            cursor_for=_report_item_cursor,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=500,
            detail={"code": "RESPONSE_TOO_LARGE", "message": "单条记录超过 24,576 字节上限"},
        ) from exc


def _latest_extract_run(db: Session, report_id: uuid.UUID) -> UFAExtractionRun | None:
    """最新 UFA 提取运行：created_at DESC + id DESC 确定性并列裁决（同秒重跑）。"""
    return (
        db.query(UFAExtractionRun)
        .filter(UFAExtractionRun.report_id == report_id)
        .order_by(UFAExtractionRun.created_at.desc(), UFAExtractionRun.id.desc())
        .first()
    )


def _ufa_chapter_summary(db: Session, report: Report) -> dict[str, Any]:
    """UFA 章节摘要：最新一次提取运行的通过项章节分布（无运行时 available=False）。

    锚定最新 `UFAExtractionRun`，避免多轮重跑双计历史结果。
    """
    extract_run = _latest_extract_run(db, report.id)
    if extract_run is None:
        return {
            "available": False,
            "extract_run_id": None,
            "rules_total": 0,
            "rules_passed": 0,
            "rules_failed": 0,
            "rules_skipped": 0,
            "chapter_distribution": [],
        }
    recon_runs = (
        db.query(UFAReconciliationRun)
        .filter(UFAReconciliationRun.extract_run_id == extract_run.id)
        .all()
    )
    recon_run_ids = [run.id for run in recon_runs]
    result_rows: list[UFAReconciliationResult] = []
    if recon_run_ids:
        result_rows = (
            db.query(UFAReconciliationResult)
            .filter(UFAReconciliationResult.run_id.in_(recon_run_ids))
            .all()
        )
    from .ufa.chapter_distribution import build_passed_chapter_distribution

    return {
        "available": True,
        "extract_run_id": str(extract_run.id),
        "rules_total": sum(int(run.rules_total or 0) for run in recon_runs),
        "rules_passed": sum(int(run.rules_passed or 0) for run in recon_runs),
        "rules_failed": sum(int(run.rules_failed or 0) for run in recon_runs),
        "rules_skipped": sum(int(run.rules_skipped or 0) for run in recon_runs),
        "chapter_distribution": build_passed_chapter_distribution(result_rows),
    }


def get_report_summary(
    db: Session, current_user: User, report_id: str | uuid.UUID
) -> dict[str, Any]:
    """端点 #6：报告摘要。

    B-1：第一条数据访问语句之前必须是 `require_report_access()`；
    白名单收缩后立即 403 `FORBIDDEN_FUND`，且错误包络绝不携带报告正文。
    """
    report = require_report_access(db, current_user, report_id)

    # 单次 GROUP BY issue_source, severity, status 同时得出二维聚合与总量。
    rows = (
        db.query(
            AuditIssue.issue_source,
            AuditIssue.severity,
            AuditIssue.status,
            func.count(AuditIssue.id),
        )
        .filter(AuditIssue.report_id == report.id)
        .group_by(
            AuditIssue.issue_source, AuditIssue.severity, AuditIssue.status,
        )
        .all()
    )
    issues_by_source: dict[str, dict[str, int]] = {}
    issue_counts = _empty_issue_counts()
    for source, severity, issue_status, count in rows:
        if issue_status == "已消除":
            continue
        source_key = source or "unknown"
        by_severity = issues_by_source.setdefault(source_key, {})
        by_severity[severity] = by_severity.get(severity, 0) + int(count)
        issue_counts[severity] = issue_counts.get(severity, 0) + int(count)
        issue_counts["total"] += int(count)

    fund = report.fund
    payload: dict[str, Any] = {
        "report_id": str(report.id),
        "fund_code": fund.code if fund else None,
        "fund_name": fund.name if fund else None,
        "report_type": report.report_type,
        "period_end": report.period_end.isoformat() if report.period_end else None,
        "version": report.version,
        "status": report.status,
        "created_at": report.created_at.isoformat() if report.created_at else None,
        "issue_counts": issue_counts,
        "issues_by_source": issues_by_source,
        "ufa_summary": _ufa_chapter_summary(db, report),
        "workbench_url": build_workbench_url(report.id),
    }
    ch_dist = payload["ufa_summary"].get("chapter_distribution")
    while (
        isinstance(ch_dist, list)
        and ch_dist
        and integration_response_size(payload) > MAX_PAYLOAD_BYTES
    ):
        ch_dist.pop()
        payload["truncated"] = True
    if integration_response_size(payload) > MAX_PAYLOAD_BYTES:
        raise HTTPException(
            status_code=500,
            detail={"code": "RESPONSE_TOO_LARGE", "message": "报告摘要超出 24,576 字节上限"},
        )
    return payload


# ---------------------------------------------------------------------------
# 端点 #7/#8/#9：章节目录/正文、问题查询、UFA 汇总
# ---------------------------------------------------------------------------


def get_sections(
    db: Session,
    current_user: User,
    report_id: str | uuid.UUID,
    *,
    mode: str = "toc",
    section_ids: str | list[str] | None = None,
    offset: int = 0,
) -> dict[str, Any]:
    """端点 #7：目录（mode=toc）或正文切片（mode=content）。

    B-1：第一条数据访问是 `require_report_access()`；白名单收缩立即 403。
    """
    report = require_report_access(db, current_user, report_id)
    sections = integration_sections.report_sections(report)
    try:
        if mode == "toc":
            return integration_sections.build_sections_toc(sections)
        if mode == "content":
            return integration_sections.build_sections_content(
                sections, section_ids=section_ids, offset=offset,
            )
    except ValueError as exc:
        raise HTTPException(
            status_code=500,
            detail={"code": "RESPONSE_TOO_LARGE", "message": "单条章节响应超过 24,576 字节上限"},
        ) from exc
    raise HTTPException(
        status_code=422,
        detail={"code": "INVALID_SECTION_MODE", "message": "mode 仅支持 toc/content"},
    )


def _issue_item_cursor(item: dict[str, Any]) -> str:
    """问题项复合游标：由 (created_at, issue_id) 生成，绝无 id-only 回退。

    分页项在内部暂存 `created_at` ISO 串（JSON 可序列化才能按完整包络量字节），
    返回前剥离，避免内部字段泄露到 DTO。
    """
    created_at = item["created_at"]
    if isinstance(created_at, str):
        created_at = datetime.fromisoformat(created_at)
    return encode_cursor(created_at, item["issue_id"])


def _issue_dto(report: Report, issue: AuditIssue) -> dict[str, Any]:
    """端点 #8 DTO：仅公开字段，不含 rule_id/unified_rule_id/task_id 等内部列。"""
    return {
        "issue_id": str(issue.id),
        "report_id": str(issue.report_id),
        "section": issue.section,
        "section_title": issue.section_title,
        "title": issue.title,
        "severity": issue.severity,
        "status": issue.status,
        "issue_source": issue.issue_source,
        "element_type": issue.element_type,
        "description": issue.description,
        "ai_suggestion": issue.ai_suggestion,
        "highlight_pos": issue.highlight_pos,
        "workbench_issue_url": build_workbench_url(report.id, issue.id),
    }


def query_issues(
    db: Session,
    current_user: User,
    report_id: str | uuid.UUID,
    *,
    severity: str | None = None,
    issue_source: str | None = None,
    status: str | None = None,
    section: str | None = None,
    limit: int = 20,
    cursor: str | None = None,
) -> dict[str, Any]:
    """端点 #8：报告内问题游标分页。

    先做报告级 `require_report_access()`（403），再套 `filter_issues_query()`
    第二道基金白名单过滤；`filter_issues_query` 绝不代替报告级 403。
    """
    report = require_report_access(db, current_user, report_id)
    limit = max(1, min(100, int(limit or 20)))

    query = db.query(AuditIssue).filter(AuditIssue.report_id == report.id)
    query = filter_issues_query(query, current_user)
    if severity:
        query = query.filter(AuditIssue.severity == severity)
    if issue_source:
        query = query.filter(AuditIssue.issue_source == issue_source)
    if status:
        query = query.filter(AuditIssue.status == status)
    if section:
        query = query.filter(AuditIssue.section == section)

    cursor_filter = None
    if cursor:
        try:
            cursor_dt, cursor_id = decode_cursor(cursor)
        except ValueError:
            raise HTTPException(
                status_code=422,
                detail={"code": "INVALID_CURSOR", "message": "分页游标无效"},
            ) from None
        # decode_cursor 已把时间归一到 UTC aware；固定 (created_at, id) 字典序续页。
        cursor_filter = or_(
            AuditIssue.created_at < cursor_dt,
            and_(AuditIssue.created_at == cursor_dt, AuditIssue.id < cursor_id),
        )

    # total 为筛选口径总量，与游标位置无关；直接 COUNT(id) 避免包子查询选择大列。
    total = int(query.with_entities(func.count(AuditIssue.id)).scalar() or 0)
    if cursor_filter is not None:
        query = query.filter(cursor_filter)
    rows = (
        query.order_by(AuditIssue.created_at.desc(), AuditIssue.id.desc())
        .limit(limit + 1)
        .all()
    )
    items: list[dict[str, Any]] = []
    for row in rows[:limit]:
        item = _issue_dto(report, row)
        item["created_at"] = (
            row.created_at.isoformat() if row.created_at else None
        )
        items.append(item)
    next_cursor = _issue_item_cursor(items[-1]) if len(rows) > limit else None
    try:
        payload = cap_paginated_payload(
            items,
            total=total,
            next_cursor=next_cursor,
            cursor_for=_issue_item_cursor,
        )
    except ValueError as exc:
        raise HTTPException(
            status_code=500,
            detail={"code": "RESPONSE_TOO_LARGE", "message": "单条记录超过 24,576 字节上限"},
        ) from exc
    # created_at 仅用于复合游标计算，不属于公开 DTO。
    for item in payload["items"]:
        item.pop("created_at", None)
    return payload


# Top 失败规则与 `fund_extractor.reconciliation.engine._summarize` 的
# `rules_failed` 同一口径：precision_exceeded 只保留在 status_counts。
FAILED_RECON_STATUSES = ("failed", "evaluation_failed", "sub_table_ambiguous")
_UFA_TOP_RULES_LIMIT = 10


def get_ufa_summary(
    db: Session, current_user: User, report_id: str | uuid.UUID
) -> dict[str, Any]:
    """端点 #9：最新一批 UFA 提取/勾稽汇总（报告级 403 先于一切）。

    缺失 `UFAExtractionRun` 时返回 `available=False` 与零值统计/空列表，
    绝不回落到历史重跑结果（不双计）。
    """
    report = require_report_access(db, current_user, report_id)
    extract_run = _latest_extract_run(db, report.id)
    if extract_run is None:
        return {
            "available": False,
            "extract_run_id": None,
            "rules_total": 0,
            "rules_passed": 0,
            "rules_failed": 0,
            "rules_skipped": 0,
            "status_counts": {},
            "top_failed_rules": [],
            "chapter_distribution": [],
        }

    recon_runs = (
        db.query(UFAReconciliationRun)
        .filter(UFAReconciliationRun.extract_run_id == extract_run.id)
        .all()
    )
    recon_run_ids = [run.id for run in recon_runs]
    status_counts: dict[str, int] = {}
    result_rows: list[UFAReconciliationResult] = []
    top_rows: list[tuple[str, int]] = []
    if recon_run_ids:
        status_counts = {
            status: int(count)
            for status, count in (
                db.query(UFAReconciliationResult.status, func.count())
                .filter(UFAReconciliationResult.run_id.in_(recon_run_ids))
                .group_by(UFAReconciliationResult.status)
                .all()
            )
        }
        # UFAReconciliationResult 模型没有 report_id 列，只能经 run_id 外键关联。
        result_rows = (
            db.query(UFAReconciliationResult)
            .filter(UFAReconciliationResult.run_id.in_(recon_run_ids))
            .all()
        )
        top_rows = (
            db.query(UFAReconciliationResult.rule_code, func.count().label("failed"))
            .filter(
                UFAReconciliationResult.run_id.in_(recon_run_ids),
                UFAReconciliationResult.status.in_(FAILED_RECON_STATUSES),
                ~UFAReconciliationResult.rule_code.ilike("UFA-EXTRACT-%"),
            )
            .group_by(UFAReconciliationResult.rule_code)
            .order_by(func.count().desc(), UFAReconciliationResult.rule_code.asc())
            .limit(_UFA_TOP_RULES_LIMIT)
            .all()
        )
    from .ufa.chapter_distribution import build_passed_chapter_distribution

    payload: dict[str, Any] = {
        "available": True,
        "extract_run_id": str(extract_run.id),
        "rules_total": sum(int(run.rules_total or 0) for run in recon_runs),
        "rules_passed": sum(int(run.rules_passed or 0) for run in recon_runs),
        "rules_failed": sum(int(run.rules_failed or 0) for run in recon_runs),
        "rules_skipped": sum(int(run.rules_skipped or 0) for run in recon_runs),
        "status_counts": status_counts,
        "top_failed_rules": [
            {"rule_code": str(rule_code or ""), "failed_count": int(count)}
            for rule_code, count in top_rows
        ],
        "chapter_distribution": build_passed_chapter_distribution(result_rows),
    }
    while payload["chapter_distribution"] and integration_response_size(payload) > MAX_PAYLOAD_BYTES:
        payload["chapter_distribution"].pop()
        payload["truncated"] = True
    while payload["top_failed_rules"] and integration_response_size(payload) > MAX_PAYLOAD_BYTES:
        payload["top_failed_rules"].pop()
        payload["truncated"] = True
    if integration_response_size(payload) > MAX_PAYLOAD_BYTES:
        raise HTTPException(
            status_code=500,
            detail={"code": "RESPONSE_TOO_LARGE", "message": "UFA 汇总超出 24,576 字节上限"},
        )
    return payload


# ---------------------------------------------------------------------------
# 端点 #1：健康检查（扩展字段）
# ---------------------------------------------------------------------------

_UFA_STATUS_COUNT_KEYS = (
    "reconciliation_current",
    "reconciliation_cross",
    "reconciliation_audit_report",
    "reconciliation_accounting",
)
_BANNED_WORD_SNAPSHOT_TYPES = ("annual", "semi", "quarterly")
_BANNED_WORDS_FLAG_KEY = "audit_channel_banned_words_enabled"


def _ufa_rules_count(status: dict[str, Any]) -> int:
    """UFARulesManager.status() 四类勾稽规则数之和。

    未加载态只返回 `loaded/rules_dir/builtin_rules`，四键缺省按 0 处理。
    """
    return sum(int(status.get(key) or 0) for key in _UFA_STATUS_COUNT_KEYS)


def _banned_words_count(db: Session) -> int:
    """annual/semi/quarterly 三快照按 `(code, name, content)` 去重后的禁用词总数。

    必须用当前 `db` 调 `_build_snapshot()`：`get_snapshot()` 会另开
    `SessionLocal()` 并写入全局 `_snapshot_cache`，健康检查不得产生这些副作用。
    合并后维度为空（返回 None）时兜底内置快照。
    """
    from . import text_audit_config_service as config_service

    seen: set[tuple[str, str, str]] = set()
    for canonical in _BANNED_WORD_SNAPSHOT_TYPES:
        snapshot = config_service._build_snapshot(db, canonical)
        if snapshot is None:
            snapshot = config_service.get_builtin_snapshot()
        for item in snapshot.banned_words:
            seen.add((item.code, item.name, item.content))
    return len(seen)


def _banned_words_enabled(db: Session) -> bool:
    """禁用词通道开关：仅显式 `"false"` 关闭（fail-open，与 pipeline 口径一致）。"""
    try:
        from ..models.models import SystemConfig

        row = (
            db.query(SystemConfig)
            .filter(SystemConfig.key == _BANNED_WORDS_FLAG_KEY)
            .first()
        )
        if row is None:
            return True
        return (row.value or "").strip().lower() != "false"
    except Exception:  # noqa: BLE001 — 读配置失败按默认开启（审核可用性优先）
        logger.warning("读取禁用词通道开关失败，按默认开启处理", exc_info=True)
        return True


def _scanner_status() -> dict[str, bool]:
    """扫描器配置/运行态；未配置不是停滞（configured 与 running 独立判定）。"""
    from . import scanner as scanner_module

    configured = bool((settings.SCAN_WATCH_DIR or "").strip()) or (
        scanner_module.get_scanner() is not None
    )
    task = scanner_module._scan_task
    return {"configured": configured, "running": task is not None and not task.done()}


def build_integration_health(db: Session) -> dict[str, Any]:
    """端点 #1：健康检查扩展字段（llm_mode + UFA/规则修订号 + 禁用词 + 扫描器）。"""
    from .rule_version_service import get_current_ruleset_revision
    from .ufa.rules_manager import get_ufa_rules_manager

    scanner = _scanner_status()
    return {
        "llm_mode": "zero_llm" if settings.SERVER_ZERO_LLM_MODE else "standard",
        "ufa_rules_count": _ufa_rules_count(get_ufa_rules_manager().status()),
        "ruleset_revision": get_current_ruleset_revision(db),
        "banned_words_count": _banned_words_count(db),
        "banned_words_enabled": _banned_words_enabled(db),
        "scanner_configured": scanner["configured"],
        "scanner_running": scanner["running"],
    }


# ---------------------------------------------------------------------------
# 端点 #10：确定性证据包
# ---------------------------------------------------------------------------

# 与 issue_triage_service 的确定性上限同源：recon_results ≤ 10、field_values ≤ 20。
_EVIDENCE_RECON_LIMIT = 10
_EVIDENCE_FIELD_VALUE_LIMIT = 20


def _evidence_error(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _shrink_mapping_texts(
    pack: dict[str, Any],
    mapping: dict[str, Any],
    priority_keys: tuple[str, ...],
) -> None:
    keys: list[str] = list(priority_keys)
    for k, v in mapping.items():
        if k not in priority_keys and isinstance(v, str) and len(v) > 64:
            keys.append(k)
    for key in keys:
        value = mapping.get(key)
        if not isinstance(value, str) or not value:
            continue
        text = value
        while text and integration_response_size(pack) > MAX_PAYLOAD_BYTES:
            step = max(256, len(text) // 4)
            text = text[: max(0, len(text) - step)]
            mapping[key] = text


def _shrink_evidence_pack(pack: dict[str, Any]) -> dict[str, Any]:
    """24 KiB 包络守卫：优先省略无界的 `rule_version_snapshot`，再缩减
    `field_values`/`recon_results`，最后按比例裁剪 `issue`/`rule` 无上限自由文本。
    """
    if integration_response_size(pack) <= MAX_PAYLOAD_BYTES:
        return pack
    pack["truncated"] = True
    if pack.get("rule_version_snapshot") is not None:
        pack["rule_version_snapshot"] = None
        if integration_response_size(pack) <= MAX_PAYLOAD_BYTES:
            return pack
    for key in ("field_values", "recon_results"):
        kept = pack[key] = list(pack.get(key) or [])
        while kept and integration_response_size(pack) > MAX_PAYLOAD_BYTES:
            kept.pop()
            if key == "recon_results":
                pack["recon_truncated"] = True
    issue = pack.get("issue")
    if isinstance(issue, dict) and integration_response_size(pack) > MAX_PAYLOAD_BYTES:
        _shrink_mapping_texts(
            pack,
            issue,
            ("description", "diff_value", "title", "section_title", "location_hint", "quote"),
        )
    rule = pack.get("rule")
    if isinstance(rule, dict) and integration_response_size(pack) > MAX_PAYLOAD_BYTES:
        _shrink_mapping_texts(
            pack,
            rule,
            ("description", "engine_ref", "name", "formula", "title"),
        )
    if integration_response_size(pack) > MAX_PAYLOAD_BYTES:
        raise _evidence_error(500, "RESPONSE_TOO_LARGE", "证据包超出 24,576 字节上限")
    return pack


def get_evidence_pack(
    db: Session,
    current_user: User,
    *,
    report_id: str | uuid.UUID,
    issue_id: str | None = None,
    rule_code: str | None = None,
) -> dict[str, Any]:
    """端点 #10：纯确定性证据包（issue_id / rule_code 二选一，同时给 issue_id 优先）。

    第一条数据访问必须是 `require_report_access()`（403 先于入参校验）；
    同空 422 INVALID_REQUEST；issue 经 `filter_issues_query` 且限定
    `AuditIssue.report_id == report.id`（防跨报告混查）；空结果 404
    EVIDENCE_NOT_FOUND。响应按完整 HTTP 包络做 24,576 B 守卫。
    """
    report = require_report_access(db, current_user, report_id)
    issue_id = (issue_id or "").strip() or None
    rule_code = (rule_code or "").strip() or None
    if issue_id is None and rule_code is None:
        raise _evidence_error(
            422, "INVALID_REQUEST", "issue_id 与 rule_code 至少提供一个"
        )
    if issue_id is not None:
        try:
            issue_uuid = uuid.UUID(issue_id)
        except (ValueError, TypeError):
            raise _evidence_error(
                422, "INVALID_REQUEST", "issue_id 必须为 UUID"
            ) from None
        query = db.query(AuditIssue).filter(
            AuditIssue.id == issue_uuid,
            AuditIssue.report_id == report.id,
        )
        issue = filter_issues_query(query, current_user).first()
        if issue is None:
            raise _evidence_error(404, "EVIDENCE_NOT_FOUND", "问题或证据不存在")
        pack = assemble_evidence_pack(db, issue)
    else:
        pack = assemble_recon_only_pack(db, report.id, [rule_code])
        if pack is None:
            raise _evidence_error(404, "EVIDENCE_NOT_FOUND", "未找到该规则的确定性证据")
    # 确定性上限再收一道（assembly 已封顶；防未来改动放宽）。
    pack["recon_results"] = list(pack.get("recon_results") or [])[:_EVIDENCE_RECON_LIMIT]
    pack["field_values"] = list(pack.get("field_values") or [])[:_EVIDENCE_FIELD_VALUE_LIMIT]
    pack.setdefault("truncated", False)
    return _shrink_evidence_pack(pack)


# ---------------------------------------------------------------------------
# 端点 #12：每日简报
# ---------------------------------------------------------------------------

_BRIEF_TOP_RISKS_LIMIT = 10


def _high_risk_pending_reports(
    db: Session, user: User, limit: int = _BRIEF_TOP_RISKS_LIMIT
) -> list[dict[str, Any]]:
    """高危（danger）待处理报告 Top N：`filter_issues_query` 实时基金白名单过滤。

    排序固定 (danger 待处理数 DESC, report_id ASC)，同数并列也确定性。
    """
    counts_q = db.query(
        AuditIssue.report_id,
        func.count(AuditIssue.id).label("danger_pending_count"),
    ).filter(
        AuditIssue.severity == "danger",
        AuditIssue.status == "待处理",
    )
    counts_q = filter_issues_query(counts_q, user)
    rows = (
        counts_q.group_by(AuditIssue.report_id)
        .order_by(func.count(AuditIssue.id).desc(), AuditIssue.report_id.asc())
        .limit(limit)
        .all()
    )
    report_ids = [row[0] for row in rows]
    if not report_ids:
        return []
    reports = {
        report.id: report
        for report in (
            db.query(Report)
            .options(joinedload(Report.fund))
            .filter(Report.id.in_(report_ids))
            .all()
        )
    }
    items: list[dict[str, Any]] = []
    for report_id, danger_count in rows:
        report = reports.get(report_id)
        if report is None:
            continue
        items.append({
            "report_id": str(report.id),
            "fund_code": report.fund.code if report.fund else None,
            "report_type": report.report_type,
            "period_end": report.period_end.isoformat() if report.period_end else None,
            "status": report.status,
            "danger_pending_count": int(danger_count),
            "workbench_url": build_workbench_url(report.id),
        })
    return items


def get_daily_brief(
    db: Session, current_user: User, *, now: datetime | None = None
) -> dict[str, Any]:
    """端点 #12：披露窗口工作日进度 + 近 3 工作日统计 + 高危待处理 Top 10 + 扫描器状态。

    高危列表与近 3 工作日统计均按当前用户基金白名单实时过滤；超 24,576 B
    时只缩减 Top 列表，绝不删核心状态字段。
    """
    moment = now or datetime.now()
    window = current_disclosure_window(moment)
    brief = {
        "generated_at": moment.isoformat(timespec="seconds"),
        "disclosure_window": {
            "in_window": window is not None,
            "progress_pct": window["progress_pct"] if window else 0,
            "window_start": window["window_start"] if window else None,
            "window_end": window["window_end"] if window else None,
            "workdays_total": window["workdays_total"] if window else 0,
            "workdays_elapsed": window["workdays_elapsed"] if window else 0,
        },
        "recent_audit_quality": compute_recent_audit_quality(
            db, workdays=3, now=moment, user=current_user,
        ),
        "high_risk_pending": _high_risk_pending_reports(db, current_user),
        "scanner": _scanner_status(),
        "truncated": False,
    }
    while (
        integration_response_size(brief) > MAX_PAYLOAD_BYTES
        and brief["high_risk_pending"]
    ):
        brief["high_risk_pending"].pop()
        brief["truncated"] = True
    return brief


# ---------------------------------------------------------------------------
# 端点 #13：confirmed 工作记忆分页导出（HTTP #13 与 MCP 共用）
# ---------------------------------------------------------------------------


def export_confirmed_memories_page(
    *,
    limit: int = 20,
    cursor: str | None = None,
) -> dict[str, Any]:
    """端点 #13：按 (updated_at, name) 升序分页导出 confirmed 记忆，受 24 KiB 守卫。"""
    safe_limit = max(1, min(int(limit), 100))
    # 仅在 export_confirmed_memories() 安全读取后的内存列表上切片；游标绝不触及文件系统。
    all_items = memory_service.export_confirmed_memories()
    total = len(all_items)

    if cursor:
        try:
            c_updated_at, c_name = decode_memory_cursor(cursor)
        except ValueError:
            raise HTTPException(
                status_code=422,
                detail={"code": "INVALID_CURSOR", "message": "分页游标无效"},
            ) from None
        filtered = [
            item for item in all_items
            if (str(item["updated_at"]), str(item["name"])) > (c_updated_at, c_name)
        ]
    else:
        filtered = all_items

    page_items = filtered[:safe_limit]
    has_more = len(filtered) > len(page_items)
    raw_next = (
        encode_memory_cursor(page_items[-1]["updated_at"], page_items[-1]["name"])
        if has_more and page_items
        else None
    )
    try:
        return cap_paginated_payload(
            page_items,
            total=total,
            next_cursor=raw_next,
            cursor_for=lambda it: encode_memory_cursor(it["updated_at"], it["name"]),
        )
    except ValueError:
        offending = page_items[0]["name"] if page_items else "<unknown>"
        raise HTTPException(
            status_code=500,
            detail={
                "code": "MEMORY_ITEM_TOO_LARGE",
                "message": f"单条 confirmed 记忆超出 {MAX_PAYLOAD_BYTES} 字节上限：{offending}",
            },
        ) from None
