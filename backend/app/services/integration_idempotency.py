"""集成上传持久幂等与提取/审核单飞执行（Phase 1b Task 2，FR-M19 / I-11 / I-12）。

单一归属（plan-review N-8）：`_PIPELINE_SLOT_SEMAPHORE`、
`_IN_FLIGHT_IDEMPOTENT_REPORTS`、`_BACKGROUND_TASKS`、本模块的 `SessionLocal`
以及两个调度/认领函数全部定义在这里；`integration_service.py` 与
`extraction_pipeline.py` 只通过模块属性调用，测试可 monkeypatch 本模块。

契约：
- `find_idempotent_upload`：未命中返回 None；同 key 同 hash 返回行（调用方
  自行执行 `require_report_access()`）；同 key 异 hash 抛 409
  `IDEMPOTENCY_CONFLICT`。
- `dispatch_state` 只有 pending/done；"正在执行" 由 PG `FOR UPDATE NOWAIT`
  行锁表示，不持久化 scheduled。
- 单飞协程先占并发槽（同时覆盖提取与 audit_only 审核）再开锁连接，锁连接
  峰值 ≤3；槽位耗尽时不得打开任何锁会话。
"""

import asyncio
import uuid
from typing import Literal

from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from ..core.database import SessionLocal
from ..models.models import IntegrationUploadIdempotency, Report

ACTIVE_PIPELINE_STATUSES = {"待提取", "待审核", "审核中"}
_PIPELINE_SLOT_SEMAPHORE = asyncio.Semaphore(3)
_IN_FLIGHT_IDEMPOTENT_REPORTS: set[str] = set()
_BACKGROUND_TASKS: set[asyncio.Task] = set()

IDEMPOTENCY_CONFLICT_MESSAGE = "相同幂等键对应了不同的文件内容"


def find_idempotent_upload(
    db: Session, *, user_id: uuid.UUID, key: str, file_sha256: str
) -> IntegrationUploadIdempotency | None:
    """按 (user_id, key) 查询持久身份；同 key 异 hash 抛 409。"""
    record = (
        db.query(IntegrationUploadIdempotency)
        .filter(
            IntegrationUploadIdempotency.user_id == user_id,
            IntegrationUploadIdempotency.idempotency_key == key,
        )
        .one_or_none()
    )
    if record is None:
        return None
    if record.file_sha256 != file_sha256:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "IDEMPOTENCY_CONFLICT",
                "message": IDEMPOTENCY_CONFLICT_MESSAGE,
            },
        )
    return record


def _lock_not_available(exc: OperationalError) -> bool:
    return (
        getattr(exc.orig, "pgcode", None) == "55P03"
        or getattr(getattr(exc.orig, "diag", None), "sqlstate", None) == "55P03"
    )


async def _execute_claimed_pipeline(
    *, task_id: str, report_id: str, session_id: str, operator_id: str, audit_only: bool,
) -> None:
    from .extraction_pipeline import run_audit_with_limit, run_extraction_pipeline

    if audit_only:
        await run_audit_with_limit(task_id, report_id, session_id)
    else:
        await run_extraction_pipeline(
            task_id=task_id, report_id=report_id,
            session_id=session_id, operator_id=operator_id,
        )


async def claim_and_run_idempotent_pipeline(
    report_id: str,
) -> Literal["ran", "busy", "done", "not_found"]:
    async with _PIPELINE_SLOT_SEMAPHORE:
        lock_db = SessionLocal()
        try:
            if lock_db.bind is not None and lock_db.bind.dialect.name == "postgresql":
                # 只禁用本锁事务的 idle timeout；连接死亡仍由 PG 自动释放行锁。
                lock_db.execute(text("SET LOCAL idle_in_transaction_session_timeout = 0"))
            record = (
                lock_db.query(IntegrationUploadIdempotency)
                .filter(
                    IntegrationUploadIdempotency.report_id == uuid.UUID(report_id),
                    IntegrationUploadIdempotency.dispatch_state == "pending",
                )
                .with_for_update(nowait=True)
                .one_or_none()
            )
            if record is None:
                exists = lock_db.query(IntegrationUploadIdempotency).filter(
                    IntegrationUploadIdempotency.report_id == uuid.UUID(report_id),
                ).one_or_none()
                return "done" if exists is not None else "not_found"

            report = lock_db.get(Report, record.report_id)
            if report.status not in ACTIVE_PIPELINE_STATUSES:
                record.dispatch_state = "done"
                lock_db.commit()
                return "done"

            await _execute_claimed_pipeline(
                task_id=str(record.task_id),
                report_id=str(record.report_id),
                session_id=str(record.task_id),
                operator_id=str(record.user_id),
                audit_only=report.status == "审核中",
            )
            lock_db.expire(report)
            fresh_report = lock_db.get(Report, record.report_id)
            record.dispatch_state = (
                "done" if fresh_report and fresh_report.status not in ACTIVE_PIPELINE_STATUSES else "pending"
            )
            lock_db.commit()
            return "ran"
        except OperationalError as exc:
            lock_db.rollback()
            if _lock_not_available(exc):
                return "busy"
            raise
        except BaseException:
            lock_db.rollback()  # 连接/进程异常退出时由 DB 自动等价回滚并释放行锁。
            raise
        finally:
            lock_db.close()


def schedule_idempotent_pipeline(report_id: str) -> Literal["scheduled", "busy"]:
    """非阻塞入队（0 DB 连接）；单飞执行协程先占并发槽再借锁连接。"""
    if report_id in _IN_FLIGHT_IDEMPOTENT_REPORTS:
        return "busy"

    async def _run_tracked() -> None:
        try:
            await claim_and_run_idempotent_pipeline(report_id)
        finally:
            _IN_FLIGHT_IDEMPOTENT_REPORTS.discard(report_id)

    _IN_FLIGHT_IDEMPOTENT_REPORTS.add(report_id)
    coro = _run_tracked()
    try:
        task = asyncio.get_running_loop().create_task(coro)
    except BaseException:
        coro.close()
        _IN_FLIGHT_IDEMPOTENT_REPORTS.discard(report_id)
        raise
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return "scheduled"
