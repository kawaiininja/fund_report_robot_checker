"""集成上传持久幂等与提取/审核单飞执行（Phase 1b Task 2，FR-M19 / I-11 / I-12）。

单一归属（plan-review N-8）：`_PIPELINE_SLOT_SEMAPHORE`、
`_IN_FLIGHT_IDEMPOTENT_REPORTS`、`_BACKGROUND_TASKS`、报告级执行租约
（`REPORT_LEASE_NAMESPACE` / `ReportLease` / `try_acquire_report_lease` /
`acquire_execution_lease`）、本模块的 `SessionLocal` 以及全部调度/认领函数
都定义在这里；其它模块只通过模块属性调用，测试可 monkeypatch 本模块。

契约：
- `find_idempotent_upload`：未命中返回 None；同 key 同 hash 返回行（调用方
  自行执行 `require_report_access()`）；同 key 异 hash 抛 409
  `IDEMPOTENCY_CONFLICT`。
- `dispatch_state` 只有 pending/done；"正在执行" 由报告级租约 + PG
  `FOR UPDATE NOWAIT` 行锁表示，不持久化 scheduled。
- 获取顺序固定：槽位 → 报告租约（try）→ 幂等行 FOR UPDATE NOWAIT。
  **请求路径任何一步都不得阻塞等待**，取不到立即 409 `REPORT_BUSY`。
- 租约在 PG 上是 `pg_try_advisory_lock(namespace, hashtext(report_id))`，由一条
  专用连接持有，退出时显式 unlock。**不用报告行锁**：流水线业务会话会 UPDATE
  `report.status`，把报告行锁持在另一条连接上会自死锁；advisory 与行锁互不干涉。
- 非 PG（SQLite 测试）降级为**进程内** per-report 注册表 + try 语义。跨连接
  互斥只由 `tests/test_phase1b_pg_report_lease.py` 的真实 PG 负例证明。
- 单飞协程先占并发槽再借连接；每份在途报告占 1 条租约连接 + 1 条锁连接，
  槽位上限 3 → 单飞锁连接峰值 ≤6；槽位耗尽时不得打开任何锁会话。
"""

import asyncio
import inspect
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Literal

from fastapi import HTTPException
from redis.exceptions import (
    ConnectionError as RedisConnectionError,
    TimeoutError as RedisTimeoutError,
)
from sqlalchemy import and_, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from ..core.database import SessionLocal
from ..models.models import AuditSession, IntegrationUploadIdempotency, Report

logger = logging.getLogger(__name__)

ACTIVE_PIPELINE_STATUSES = {"待提取", "待审核", "审核中"}
_PIPELINE_SLOT_SEMAPHORE = asyncio.Semaphore(3)
_IN_FLIGHT_IDEMPOTENT_REPORTS: set[str] = set()
_BACKGROUND_TASKS: set[asyncio.Task] = set()
_TRANSIENT_RETRY_MAX_ATTEMPTS = 2
_TRANSIENT_RETRY_BACKOFF_SECONDS = (0.5, 1.5)
_MAX_PIPELINE_ERROR_CHARS = 4000


def is_redis_pipeline_error(exc: BaseException) -> bool:
    transient_types = (RedisConnectionError, RedisTimeoutError)
    return isinstance(exc, transient_types) or (
        isinstance(exc, RuntimeError) and isinstance(exc.__cause__, transient_types)
    )


def is_transient_pipeline_error(exc: BaseException) -> bool:
    """仅对瞬时数据库/网络超时异常重试，文件缺失或逻辑异常直接判永久失败。"""
    return is_redis_pipeline_error(exc) or isinstance(
        exc, (OperationalError, TimeoutError, ConnectionError)
    )


def _truncate_pipeline_error(message: str | None) -> str:
    text_val = (message or "").strip()
    return text_val[:_MAX_PIPELINE_ERROR_CHARS] if text_val else "审核流水线执行失败"


def _safe_rollback(db: Session) -> None:
    try:
        db.rollback()
    except Exception:
        pass


def _disable_idle_in_transaction_timeout(lock_db: Session) -> None:
    bind = None
    if hasattr(lock_db, "get_bind"):
        try:
            bind = lock_db.get_bind()
        except Exception:
            bind = getattr(lock_db, "bind", None)
    else:
        bind = getattr(lock_db, "bind", None)
    if bind is not None and bind.dialect.name == "postgresql":
        # 只禁用本锁事务的 idle timeout；连接死亡仍由 PG 自动释放行锁。
        lock_db.execute(text("SET LOCAL idle_in_transaction_session_timeout = 0"))


def is_session_completed(task_id: str | uuid.UUID | None) -> bool:
    if task_id is None:
        return False
    try:
        tid = uuid.UUID(str(task_id))
    except (ValueError, TypeError, AttributeError):
        return False
    db = SessionLocal()
    try:
        session = db.get(AuditSession, tid)
        return session is not None and session.completed_at is not None
    except Exception:
        logger.warning(
            "[Idempotency] 查询会话完成状态失败 task_id=%s", tid, exc_info=True,
        )
        return False
    finally:
        db.close()


def _apply_final_dispatch_state(
    db: Session,
    record_pk: Any,
    report_uuid: uuid.UUID,
    task_uuid: uuid.UUID,
) -> None:
    fresh_report = db.get(Report, report_uuid)
    fresh_session = db.get(AuditSession, task_uuid)
    record = db.get(IntegrationUploadIdempotency, record_pk)
    if record is not None:
        completed = (fresh_session is not None and fresh_session.completed_at is not None) or (
            fresh_report is not None and fresh_report.status not in ACTIVE_PIPELINE_STATUSES
        )
        record.dispatch_state = "done" if completed else "pending"
        db.commit()


def record_session_pipeline_failure(
    task_id: str | uuid.UUID | None,
    error_message: str | None,
    *,
    mark_idempotency_done: bool = True,
) -> bool:
    """将流水线永久失败写入 AuditSession，并在需要时结束幂等行的恢复权。"""
    if task_id is None:
        return False
    try:
        tid = uuid.UUID(str(task_id))
    except (ValueError, TypeError, AttributeError):
        return False

    err = _truncate_pipeline_error(error_message)
    db = SessionLocal()
    try:
        updated = False
        session = db.get(AuditSession, tid)
        if session is not None and session.completed_at is None:
            if session.pipeline_failed_at is None:
                session.pipeline_failed_at = datetime.now(timezone.utc)
            if not session.pipeline_error:
                session.pipeline_error = err
            updated = True
        if mark_idempotency_done:
            idem_rows = (
                db.query(IntegrationUploadIdempotency)
                .filter(
                    IntegrationUploadIdempotency.task_id == tid,
                    IntegrationUploadIdempotency.dispatch_state == "pending",
                )
                .update({"dispatch_state": "done"}, synchronize_session=False)
            )
            if idem_rows:
                updated = True
        if updated:
            db.commit()
        return updated
    except Exception:
        db.rollback()
        logger.warning(
            "[Idempotency] 持久化会话失败终态失败 task_id=%s", tid, exc_info=True,
        )
        return False
    finally:
        db.close()

IDEMPOTENCY_CONFLICT_MESSAGE = "相同幂等键对应了不同的文件内容"

# 固定命名空间（ASCII "P1B1"），避免与其它 advisory 用途冲突。
REPORT_LEASE_NAMESPACE = 0x50314231
_REPORT_LEASES: set[str] = set()

REPORT_BUSY_MESSAGE = "该报告正在执行提取或审核，请稍后再试"
REPORT_SLOTS_FULL_MESSAGE = "系统执行槽位已满，请稍后再试"

_LEASE_TRY_SQL = text("SELECT pg_try_advisory_lock(:ns, hashtext(:rid))")
_LEASE_UNLOCK_SQL = text("SELECT pg_advisory_unlock(:ns, hashtext(:rid))")


def report_busy_error(message: str = REPORT_BUSY_MESSAGE) -> HTTPException:
    return HTTPException(
        status_code=409, detail={"code": "REPORT_BUSY", "message": message},
    )


class ReportLease:
    """报告级执行租约。`release()` 幂等；PG 侧必须显式 unlock。"""

    def __init__(
        self,
        report_id: str,
        conn: Any | None = None,
        slot_sem: asyncio.Semaphore | None = None,
    ):
        self.report_id = report_id
        self._conn = conn
        self._slot_sem = slot_sem
        self._released = False

    @property
    def holds_slot(self) -> bool:
        return self._slot_sem is not None

    def _release_slot(self) -> None:
        if self._slot_sem is not None:
            sem, self._slot_sem = self._slot_sem, None
            sem.release()

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        if self._conn is None:
            _REPORT_LEASES.discard(self.report_id)
            self._release_slot()
            return
        try:
            self._conn.execute(
                _LEASE_UNLOCK_SQL,
                {"ns": REPORT_LEASE_NAMESPACE, "rid": self.report_id},
            )
            self._conn.commit()
        except BaseException as exc:
            # 会话级 advisory 锁不随事务结束释放；unlock 失败（含 BaseException）
            # 必须丢弃连接，否则锁随连接池复用泄漏，该报告将永久 REPORT_BUSY。
            logger.warning(
                "报告租约释放失败，丢弃连接 report_id=%s", self.report_id, exc_info=True,
            )
            try:
                self._conn.invalidate()
            except Exception:
                logger.warning(
                    "报告租约连接丢弃失败 report_id=%s", self.report_id, exc_info=True,
                )
            if not isinstance(exc, Exception):
                raise
        finally:
            self._conn.close()
            self._release_slot()


class MultiReportLease:
    """单连接持有的多份报告执行租约（供批量清空前置探测使用，避免耗尽连接池）。"""

    def __init__(self, report_ids: list[str], conn: Any | None = None):
        self._rids = list(report_ids)
        self._conn = conn
        self._released = False

    def release(self) -> None:
        if self._released:
            return
        self._released = True
        if self._conn is None:
            for rid in self._rids:
                _REPORT_LEASES.discard(rid)
            return
        try:
            for rid in self._rids:
                self._conn.execute(
                    _LEASE_UNLOCK_SQL,
                    {"ns": REPORT_LEASE_NAMESPACE, "rid": rid},
                )
            self._conn.commit()
        except BaseException as exc:
            logger.warning(
                "批量报告租约释放失败，丢弃连接 count=%d", len(self._rids), exc_info=True,
            )
            try:
                self._conn.invalidate()
            except Exception:
                logger.warning("批量报告租约连接丢弃失败", exc_info=True)
            if not isinstance(exc, Exception):
                raise
        finally:
            self._conn.close()


def try_acquire_report_lease(report_id: str, *, bind: Any) -> ReportLease | None:
    """try 语义、永不等待：取不到立即返回 None（非 PG 为进程内降级）。"""
    rid = str(report_id)
    if bind.dialect.name != "postgresql":
        if rid in _REPORT_LEASES:
            return None
        _REPORT_LEASES.add(rid)
        return ReportLease(rid)
    conn = bind.connect()
    acquired = False
    try:
        acquired = bool(
            conn.execute(
                _LEASE_TRY_SQL, {"ns": REPORT_LEASE_NAMESPACE, "rid": rid},
            ).scalar()
        )
        # 会话级 advisory 锁跨 commit 保留；提交以结束事务，避免 idle-in-transaction。
        conn.commit()
    except BaseException:
        if acquired:
            try:
                conn.invalidate()
            except Exception:
                logger.warning(
                    "获取租约提交失败后丢弃连接失败 report_id=%s", rid, exc_info=True,
                )
        conn.close()
        raise
    if not acquired:
        conn.close()
        return None
    return ReportLease(rid, conn)


def try_acquire_report_leases(
    report_ids: list[Any] | set[Any] | tuple[Any, ...], *, bind: Any,
) -> tuple[MultiReportLease | None, str | None]:
    """单连接非阻塞批量 try 获取多份报告租约；任一被占立即回滚释放并返回 (None, busy_rid)。"""
    rids = sorted({str(r) for r in report_ids})
    if not rids:
        return MultiReportLease([], None), None
    if bind.dialect.name != "postgresql":
        acquired: list[str] = []
        for rid in rids:
            if rid in _REPORT_LEASES:
                for prev in acquired:
                    _REPORT_LEASES.discard(prev)
                return None, rid
            _REPORT_LEASES.add(rid)
            acquired.append(rid)
        return MultiReportLease(acquired), None

    conn = bind.connect()
    acquired_pg: list[str] = []
    try:
        for rid in rids:
            ok = bool(
                conn.execute(
                    _LEASE_TRY_SQL, {"ns": REPORT_LEASE_NAMESPACE, "rid": rid},
                ).scalar()
            )
            if not ok:
                for prev in acquired_pg:
                    conn.execute(
                        _LEASE_UNLOCK_SQL,
                        {"ns": REPORT_LEASE_NAMESPACE, "rid": prev},
                    )
                conn.commit()
                conn.close()
                return None, rid
            acquired_pg.append(rid)
        conn.commit()
        return MultiReportLease(acquired_pg, conn), None
    except BaseException:
        if acquired_pg:
            try:
                conn.invalidate()
            except Exception:
                logger.warning("批量获取租约异常后丢弃连接失败", exc_info=True)
        conn.close()
        raise


def _try_acquire_slot() -> asyncio.Semaphore | None:
    sem = _PIPELINE_SLOT_SEMAPHORE
    if sem.locked():
        return None
    if hasattr(sem, "_value"):
        sem._value -= 1
    return sem


def acquire_execution_lease(report_id: str, *, bind: Any) -> ReportLease:
    """请求路径统一门禁：原子占槽 → 报告租约 try；取不到立即 409，绝不等待。"""
    slot = _try_acquire_slot()
    if slot is None:
        raise report_busy_error(REPORT_SLOTS_FULL_MESSAGE)
    try:
        lease = try_acquire_report_lease(report_id, bind=bind)
    except BaseException:
        slot.release()
        raise
    if lease is None:
        slot.release()
        raise report_busy_error()
    lease._slot_sem = slot
    return lease


def latest_session_ordering() -> tuple:
    """最新会话排序：started_at desc → 活跃未失败会话优先 → id desc。

    新提交/重审的最新会话（即使已更快完成）优先于历史上被遗弃的旧活跃会话；
    只有当 `started_at`（事务时间戳 `server_default=func.now()`）同值并列时，
    才由活跃未失败会话优先、再按 `id desc` 确定性裁决。
    """
    return (
        AuditSession.started_at.desc(),
        and_(
            AuditSession.completed_at.is_(None),
            AuditSession.pipeline_failed_at.is_(None),
        ).desc(),
        AuditSession.id.desc(),
    )


def close_pending_idempotency_for_report(
    db: Session, report_id: uuid.UUID | str,
) -> int:
    """手工触发重审或提交复核终态时，关闭同报告遗留 pending 幂等恢复权（不自行 commit）。"""
    try:
        rid = uuid.UUID(str(report_id))
    except (ValueError, TypeError, AttributeError):
        return 0
    return (
        db.query(IntegrationUploadIdempotency)
        .filter(
            IntegrationUploadIdempotency.report_id == rid,
            IntegrationUploadIdempotency.dispatch_state == "pending",
        )
        .update({"dispatch_state": "done"}, synchronize_session=False)
    )


def idempotency_owns_active_session(record, latest_session) -> bool:
    """幂等行只在“最新审计会话 == 其 task_id”时拥有该报告的执行/恢复权。"""
    return (
        record is not None
        and latest_session is not None
        and latest_session.id == record.task_id
    )


def spawn_background_task(coro) -> asyncio.Task:
    """统一强引用调度器：所有后台流水线任务经此创建，防悬空 Task 被 GC。"""
    try:
        task = asyncio.get_running_loop().create_task(coro)
    except BaseException:
        coro.close()
        raise
    _BACKGROUND_TASKS.add(task)
    task.add_done_callback(_BACKGROUND_TASKS.discard)
    return task


async def run_with_report_lease(lease: ReportLease, runner: Callable, *args, **kwargs) -> None:
    """BackgroundTasks 适配：请求路径取得槽位与租约，执行完毕（含异常）后释放。"""
    try:
        if lease.holds_slot:
            result = runner(*args, **kwargs)
            if inspect.isawaitable(result):
                await result
        else:
            async with _PIPELINE_SLOT_SEMAPHORE:
                result = runner(*args, **kwargs)
                if inspect.isawaitable(result):
                    await result
    finally:
        lease.release()


def _consume_pipeline_exception(
    report_id: str, exc: BaseException, *, task_id: str | None = None,
) -> None:
    """后台任务异常必须被消费：日志 + 任务失败态 + 回滚报告状态。"""
    logger.error(
        "[Idempotency] 后台流水线异常 report_id=%s err=%s", report_id, exc, exc_info=exc,
    )
    resolved_task_id = task_id
    db = SessionLocal()
    try:
        rid = uuid.UUID(str(report_id))
        if resolved_task_id is None:
            record = (
                db.query(IntegrationUploadIdempotency)
                .filter(IntegrationUploadIdempotency.report_id == rid)
                .one_or_none()
            )
            if record is not None:
                resolved_task_id = str(record.task_id)
        if resolved_task_id is not None:
            try:
                tid = uuid.UUID(str(resolved_task_id))
            except (ValueError, TypeError, AttributeError):
                tid = None
            if tid is not None:
                session_row = db.get(AuditSession, tid)
                if session_row is not None and session_row.completed_at is not None:
                    (
                        db.query(IntegrationUploadIdempotency)
                        .filter(
                            IntegrationUploadIdempotency.task_id == tid,
                            IntegrationUploadIdempotency.dispatch_state == "pending",
                        )
                        .update({"dispatch_state": "done"}, synchronize_session=False)
                    )
                    db.commit()
                    logger.warning(
                        "[Idempotency] 会话已完成，忽略后续锁/收口异常并收口幂等状态 report_id=%s task_id=%s",
                        report_id, resolved_task_id,
                    )
                    return
        report = db.get(Report, rid)
        if report is not None and report.status == "审核中":
            report.status = "待审核"
            db.commit()
    except Exception:
        _safe_rollback(db)
        logger.warning(
            "[Idempotency] 失败态回滚报告状态失败 report_id=%s", report_id, exc_info=True,
        )
    finally:
        db.close()
    if resolved_task_id is None:
        return
    record_session_pipeline_failure(resolved_task_id, str(exc))
    from ..routers.tasks import fail_task

    try:
        fail_task(resolved_task_id, str(exc))
    except Exception:
        logger.warning(
            "[Idempotency] 失败状态写入 Redis 失败 task_id=%s", resolved_task_id, exc_info=True,
        )


def spawn_report_pipeline(
    report_id: str,
    runner: Callable,
    *,
    bind: Any,
    args: tuple = (),
    kwargs: dict | None = None,
    task_id: str | None = None,
) -> asyncio.Task:
    """后台报告级流水线统一调度：槽位 → 租约 try → 强引用 → 异常消费。"""

    async def _run() -> None:
        async with _PIPELINE_SLOT_SEMAPHORE:
            lease = None
            try:
                lease = try_acquire_report_lease(report_id, bind=bind)
                if lease is None:
                    logger.info(
                        "[Idempotency] 报告已有活跃执行，跳过本次后台调度 report_id=%s",
                        report_id,
                    )
                    if task_id:
                        from .scanner import update_scan_log_stage

                        update_scan_log_stage(
                            task_id, status="skipped", sub_stage="lease_busy",
                        )
                    return
                result = runner(*args, **(kwargs or {}))
                if inspect.isawaitable(result):
                    await result
            except asyncio.CancelledError:
                raise
            except BaseException as exc:
                _consume_pipeline_exception(report_id, exc, task_id=task_id)
            finally:
                if lease is not None:
                    lease.release()

    return spawn_background_task(_run())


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
        await run_audit_with_limit(
            task_id, report_id, session_id, raise_on_error=True, persist_failure=False,
        )
    else:
        await run_extraction_pipeline(
            task_id=task_id, report_id=report_id,
            session_id=session_id, operator_id=operator_id,
            raise_on_error=True, persist_failure=False,
        )


async def claim_and_run_idempotent_pipeline(
    report_id: str,
) -> Literal["ran", "busy", "done", "not_found"]:
    async with _PIPELINE_SLOT_SEMAPHORE:
        lock_db = SessionLocal()
        lease = None
        try:
            lease = try_acquire_report_lease(report_id, bind=lock_db.get_bind())
            if lease is None:
                return "busy"
            _disable_idle_in_transaction_timeout(lock_db)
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

            latest_session = (
                lock_db.query(AuditSession)
                .filter(AuditSession.report_id == record.report_id)
                .order_by(*latest_session_ordering())
                .first()
            )
            if not idempotency_owns_active_session(record, latest_session):
                # 已被新会话接管：旧幂等行不再拥有恢复权，绝不用旧 S1 与新 S2 并发审核。
                record.dispatch_state = "done"
                lock_db.commit()
                return "done"

            record_pk = record.id
            task_uuid = record.task_id
            report_uuid = record.report_id
            user_uuid = record.user_id
            audit_only = report.status == "审核中"

            for attempt in range(_TRANSIENT_RETRY_MAX_ATTEMPTS + 1):
                if attempt > 0:
                    backoff = _TRANSIENT_RETRY_BACKOFF_SECONDS[
                        min(attempt - 1, len(_TRANSIENT_RETRY_BACKOFF_SECONDS) - 1)
                    ]
                    if backoff > 0:
                        await asyncio.sleep(backoff)
                    try:
                        lock_db.expire_all()
                        record = lock_db.get(IntegrationUploadIdempotency, record_pk)
                        report = lock_db.get(Report, report_uuid)
                        latest_session = (
                            lock_db.query(AuditSession)
                            .filter(AuditSession.report_id == report_uuid)
                            .order_by(*latest_session_ordering())
                            .first()
                        )
                    except OperationalError as refresh_exc:
                        if _lock_not_available(refresh_exc):
                            raise
                        logger.warning(
                            "[Idempotency] lock_db 重试刷新连接失效，正在重连 report_id=%s",
                            report_id, exc_info=True,
                        )
                        _safe_rollback(lock_db)
                        lock_db.close()
                        lock_db = SessionLocal()
                        _disable_idle_in_transaction_timeout(lock_db)
                        record = (
                            lock_db.query(IntegrationUploadIdempotency)
                            .filter(IntegrationUploadIdempotency.id == record_pk)
                            .with_for_update(nowait=True)
                            .one_or_none()
                        )
                        report = lock_db.get(Report, report_uuid)
                        latest_session = (
                            lock_db.query(AuditSession)
                            .filter(AuditSession.report_id == report_uuid)
                            .order_by(*latest_session_ordering())
                            .first()
                        )
                    if (
                        record is None
                        or record.dispatch_state != "pending"
                        or report is None
                        or report.status not in ACTIVE_PIPELINE_STATUSES
                        or not idempotency_owns_active_session(record, latest_session)
                    ):
                        if record is not None and record.dispatch_state != "done":
                            record.dispatch_state = "done"
                            lock_db.commit()
                        return "done"
                    audit_only = report.status == "审核中"

                try:
                    await _execute_claimed_pipeline(
                        task_id=str(task_uuid),
                        report_id=str(report_uuid),
                        session_id=str(task_uuid),
                        operator_id=str(user_uuid),
                        audit_only=audit_only,
                    )
                    break
                except Exception as exc:
                    if is_transient_pipeline_error(exc) and attempt < _TRANSIENT_RETRY_MAX_ATTEMPTS:
                        logger.warning(
                            "[Idempotency] 流水线瞬时异常，租约内准备重投 report_id=%s attempt=%d err=%s",
                            report_id, attempt + 1, exc,
                        )
                        continue
                    if is_redis_pipeline_error(exc):
                        lock_db.expire_all()
                        report_row = lock_db.get(Report, report_uuid)
                        if report_row is not None and report_row.status == "审核中":
                            report_row.status = "待审核"
                        lock_db.commit()
                        logger.warning(
                            "[Idempotency] Redis 重试耗尽，保留幂等恢复权 report_id=%s",
                            report_id,
                        )
                        return "ran"
                    err_msg = _truncate_pipeline_error(str(exc))
                    lock_db.expire_all()
                    session_row = lock_db.get(AuditSession, task_uuid)
                    session_completed = session_row is not None and session_row.completed_at is not None
                    if session_row is not None and not session_completed:
                        if session_row.pipeline_failed_at is None:
                            session_row.pipeline_failed_at = datetime.now(timezone.utc)
                        if not session_row.pipeline_error:
                            session_row.pipeline_error = err_msg
                    record_row = lock_db.get(IntegrationUploadIdempotency, record_pk)
                    if record_row is not None:
                        record_row.dispatch_state = "done"
                    lock_db.commit()
                    if not session_completed:
                        from ..routers.tasks import fail_task

                        try:
                            fail_task(str(task_uuid), err_msg)
                        except Exception:
                            logger.warning(
                                "[Idempotency] 失败状态写入 Redis 失败 task_id=%s", task_uuid, exc_info=True,
                            )
                    return "ran"

            try:
                lock_db.expire_all()
                _apply_final_dispatch_state(lock_db, record_pk, report_uuid, task_uuid)
            except OperationalError as finalize_exc:
                if _lock_not_available(finalize_exc):
                    raise
                logger.warning(
                    "[Idempotency] 锁会话收口提交失败，改用新事务确认终态 report_id=%s",
                    report_id, exc_info=True,
                )
                _safe_rollback(lock_db)
                finalize_db = SessionLocal()
                try:
                    _apply_final_dispatch_state(finalize_db, record_pk, report_uuid, task_uuid)
                finally:
                    finalize_db.close()
            return "ran"
        except OperationalError as exc:
            _safe_rollback(lock_db)
            if _lock_not_available(exc):
                return "busy"
            raise
        except BaseException:
            _safe_rollback(lock_db)  # 连接/进程异常退出时由 DB 自动等价回滚并释放行锁。
            raise
        finally:
            try:
                lock_db.close()
            finally:
                if lease is not None:
                    lease.release()


def schedule_idempotent_pipeline(report_id: str) -> Literal["scheduled", "busy"]:
    """非阻塞入队（0 DB 连接）；单飞执行协程先占并发槽再借锁连接。"""
    if report_id in _IN_FLIGHT_IDEMPOTENT_REPORTS:
        return "busy"

    async def _run_tracked() -> None:
        try:
            await claim_and_run_idempotent_pipeline(report_id)
        except asyncio.CancelledError:
            raise
        except BaseException as exc:
            _consume_pipeline_exception(report_id, exc)
        finally:
            _IN_FLIGHT_IDEMPOTENT_REPORTS.discard(report_id)

    _IN_FLIGHT_IDEMPOTENT_REPORTS.add(report_id)
    try:
        spawn_background_task(_run_tracked())
    except BaseException:
        _IN_FLIGHT_IDEMPOTENT_REPORTS.discard(report_id)
        raise
    return "scheduled"
