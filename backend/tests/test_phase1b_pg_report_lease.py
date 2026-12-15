"""BE-1（P1B-I6 / I2）真实 PostgreSQL 负例：跨连接报告级互斥与删除竞争。

**必须**指向专用库 `phase1b_acceptance`（严禁 dev `auditdb`）：

    TEST_PG_DATABASE_URL=postgresql://audit:auditpwd123@localhost:5432/phase1b_acceptance \
        .venv/bin/python -m pytest tests/test_phase1b_pg_report_lease.py -q

`TEST_PG_DATABASE_URL` 未配置时 skip；skip 不能记为真实并发 PASS。
每个「不得阻塞」断言都用 `asyncio.wait_for` 超时包裹 + 会话级 `statement_timeout`
双保险，并断言耗时上界——绝不以「跑完了」冒充不阻塞。
"""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from app.models.models import (
    AuditIssue,
    AuditSession,
    AuditSkillRun,
    AuditTask,
    ExtractedBasicInfo,
    ExtractedFinancialIndicator,
    ExtractedNavPerformance,
    ExtractedPortfolio,
    ExtractedShareChange,
    IntegrationUploadIdempotency,
    Report,
    RobotChatMessage,
    RuleExecutionLog,
    UFAExtractionRun,
    UFAFieldValue,
    UFAReconciliationResult,
    UFAReconciliationRun,
)
from app.services import audit_pipeline, integration_idempotency, integration_service
from app.services.report_cleanup import clear_all_reports_and_issues, delete_single_report
from tests.conftest import seed_fund, seed_report, seed_user

# 删除路径必须立即返回；3s 是「阻塞」与「立即」之间的判别阈值。
_IMMEDIATE_BUDGET_SEC = 2.0
_WAIT_TIMEOUT_SEC = 6.0
_STATEMENT_TIMEOUT = "3s"


@pytest.fixture
def pg_engine():
    dsn = os.environ.get("TEST_PG_DATABASE_URL")
    if not dsn:
        pytest.skip("TEST_PG_DATABASE_URL 未配置；真实 PG 负例门禁执行")
    engine = create_engine(dsn)
    yield engine
    engine.dispose()


@pytest.fixture
def pg_session_factory(pg_engine):
    return sessionmaker(bind=pg_engine, autoflush=False, expire_on_commit=False)


def _clear_leases():
    leases = getattr(integration_idempotency, "_REPORT_LEASES", None)
    if leases is not None:
        leases.clear()


@pytest.fixture
def pg_env(pg_engine, pg_session_factory, monkeypatch):
    monkeypatch.setattr(integration_idempotency, "SessionLocal", pg_session_factory)
    _clear_leases()
    yield pg_session_factory
    _clear_leases()


def _seed(db, *, status="待提取"):
    user = seed_user(db, username=f"pglease-{uuid.uuid4().hex[:8]}", role="admin")
    report = seed_report(db, seed_fund(db, code=uuid.uuid4().hex[:6]), status=status)
    session = AuditSession(report_id=report.id, operator=user.id)
    db.add(session)
    db.flush()
    record = IntegrationUploadIdempotency(
        user_id=user.id, idempotency_key=uuid.uuid4().hex, file_sha256="a" * 64,
        report_id=report.id, task_id=session.id, dispatch_state="pending",
    )
    db.add(record)
    db.commit()
    return user, report, session, record


def _hold_inflight(pg_engine, pg_session_factory, record, *, lease=True, row_lock=True):
    """连接 A 模拟另一 worker 在途执行：按固定顺序持租约 + 幂等行锁，均不提交。"""
    held_lease = (
        integration_idempotency.try_acquire_report_lease(str(record.report_id), bind=pg_engine)
        if lease else None
    )
    if lease:
        assert held_lease is not None
    lock_a = pg_session_factory()
    if row_lock:
        lock_a.query(IntegrationUploadIdempotency).filter_by(id=record.id).with_for_update().one()
    return held_lease, lock_a


def _release_inflight(held_lease, lock_a):
    try:
        lock_a.rollback()
    finally:
        lock_a.close()
    if held_lease is not None:
        held_lease.release()


async def _delete_with_budget(db_b, report_id, user):
    """在超时包裹下跑同步删除；返回 (HTTPException | None, 耗时, 结果)。"""
    db_b.execute(text(f"SET statement_timeout = '{_STATEMENT_TIMEOUT}'"))
    db_b.commit()
    started = time.monotonic()
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(delete_single_report, db_b, str(report_id), user),
            timeout=_WAIT_TIMEOUT_SEC,
        )
        return None, time.monotonic() - started, result
    except HTTPException as exc:
        return exc, time.monotonic() - started, None


def _assert_no_fk_violation(exc: HTTPException | None):
    assert exc is not None, "删除竟成功返回：在途报告的删除必须被租约/行锁挡住"
    assert exc.status_code == 409, f"期望立即 409，实际 {exc.status_code}: {exc.detail}"
    assert exc.detail["code"] == "REPORT_BUSY"
    cause = exc.__cause__
    while cause is not None:
        assert type(cause).__name__ != "ForeignKeyViolation", "删除路径出现 ForeignKeyViolation"
        assert getattr(cause, "pgcode", None) != "23503", "删除路径出现 FK 违约 23503"
        assert "violates foreign key constraint" not in str(cause).lower()
        cause = cause.__cause__


@pytest.mark.parametrize("lease,row_lock", [(True, True), (False, True), (True, False)])
async def test_delete_inflight_report_is_immediate_409_not_blocked(
    pg_engine, pg_env, lease, row_lock,
):
    """A 持租约/幂等行锁未提交，B 删除必须**立即** 409 REPORT_BUSY，不得阻塞。

    三种持锁组合分别判别两层防线：租约 try 与幂等行 FOR UPDATE NOWAIT。
    """
    factory = pg_env
    db_seed = factory()
    db_b = factory()
    held_lease = lock_a = None
    try:
        user, report, session, record = _seed(db_seed)
        db_seed.expunge_all()
        held_lease, lock_a = _hold_inflight(
            pg_engine, factory, record, lease=lease, row_lock=row_lock,
        )
        issue = AuditIssue(
            report_id=report.id, severity="warning", section="§1", title="在途新增子行",
            description="删除等待期间不得因新增子行触发 FK 500", status="待处理",
        )
        db_seed.add(issue)
        db_seed.commit()

        exc, elapsed, result = await _delete_with_budget(db_b, report.id, user)

        _assert_no_fk_violation(exc)
        assert elapsed < _IMMEDIATE_BUDGET_SEC, f"删除阻塞了 {elapsed:.2f}s（事件循环自死锁）"
        assert result is None
        db_b.expire_all()
        assert db_b.get(Report, report.id) is not None
        assert db_b.query(IntegrationUploadIdempotency).filter_by(report_id=report.id).count() == 1
        assert db_b.query(AuditIssue).filter_by(report_id=report.id).count() == 1
    finally:
        if lock_a is not None:
            _release_inflight(held_lease, lock_a)
        db_b.close()
        db_seed.close()


@pytest.mark.parametrize("force_rerun", [False, True])
async def test_trigger_audit_conflicts_across_connections_without_second_pipeline(
    pg_engine, pg_env, force_rerun,
):
    """A 在途执行，B 调 #3（含 force_rerun=True）→ 409，且没有第二条流水线启动。"""
    factory = pg_env
    db_seed = factory()
    db_b = factory()
    held_lease = lock_a = None
    scheduled = []
    try:
        user, report, session, record = _seed(db_seed, status="待提取")
        held_lease, lock_a = _hold_inflight(pg_engine, factory, record)

        import unittest.mock as _mock

        with _mock.patch.object(
            audit_pipeline, "schedule_audit_pipeline",
            side_effect=lambda **kw: scheduled.append(kw),
        ):
            db_b.execute(text(f"SET statement_timeout = '{_STATEMENT_TIMEOUT}'"))
            db_b.commit()
            started = time.monotonic()
            with pytest.raises(HTTPException) as excinfo:
                await asyncio.wait_for(
                    asyncio.to_thread(
                        integration_service.trigger_audit,
                        db_b, user, str(report.id),
                        force_rerun=force_rerun,
                        init_task_fn=lambda *a, **k: None,
                        fail_task_fn=lambda *a, **k: None,
                    ),
                    timeout=_WAIT_TIMEOUT_SEC,
                )
            elapsed = time.monotonic() - started

        assert excinfo.value.status_code == 409
        assert excinfo.value.detail["code"] == "REPORT_BUSY"
        assert elapsed < _IMMEDIATE_BUDGET_SEC, f"#3 门禁阻塞了 {elapsed:.2f}s"
        assert scheduled == []
        db_b.expire_all()
        assert db_b.query(AuditSession).filter_by(report_id=report.id).count() == 1
        assert db_b.get(Report, report.id).status == "待提取"
    finally:
        if lock_a is not None:
            _release_inflight(held_lease, lock_a)
        db_b.close()
        db_seed.close()


async def test_old_idempotency_row_exits_after_new_session_takeover(pg_engine, pg_env):
    """S2 接管后原 key 重放：旧幂等行标记 done 并退出，不复用旧 task_id 并发审核。"""
    factory = pg_env
    db = factory()
    try:
        user, report, old_session, record = _seed(db, status="审核中")
        newer = AuditSession(report_id=report.id, operator=user.id)
        db.add(newer)
        db.commit()
        assert newer.started_at >= old_session.started_at

        executed = []

        async def fake_execute(**kwargs):
            executed.append(kwargs)

        import unittest.mock as _mock

        with _mock.patch.object(integration_idempotency, "_execute_claimed_pipeline", fake_execute):
            result = await integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id))

        assert result == "done"
        assert executed == [], f"旧 task_id 被复用并发审核: {executed}"
        db.expire_all()
        assert db.get(IntegrationUploadIdempotency, record.id).dispatch_state == "done"
    finally:
        db.close()


async def test_report_lease_is_mutually_exclusive_across_connections(pg_engine, pg_env):
    """同一报告：A 持租约时 B 的 try 必须立即失败；A 释放后 B 可取得。"""
    rid = str(uuid.uuid4())
    lease_a = integration_idempotency.try_acquire_report_lease(rid, bind=pg_engine)
    assert lease_a is not None
    try:
        started = time.monotonic()
        lease_b = await asyncio.wait_for(
            asyncio.to_thread(
                integration_idempotency.try_acquire_report_lease, rid, bind=pg_engine,
            ),
            timeout=_WAIT_TIMEOUT_SEC,
        )
        assert lease_b is None
        assert time.monotonic() - started < _IMMEDIATE_BUDGET_SEC
    finally:
        lease_a.release()

    lease_c = integration_idempotency.try_acquire_report_lease(rid, bind=pg_engine)
    assert lease_c is not None
    lease_c.release()


async def test_lease_is_real_pg_advisory_lock_not_process_registry(pg_engine, pg_env):
    """跨连接互斥必须由 PG advisory 锁承担，不得退化为进程内注册表。"""
    rid = str(uuid.uuid4())
    ns = integration_idempotency.REPORT_LEASE_NAMESPACE
    params = {"ns": ns, "rid": rid}
    try_sql = text("SELECT pg_try_advisory_lock(:ns, hashtext(:rid))")
    unlock_sql = text("SELECT pg_advisory_unlock(:ns, hashtext(:rid))")

    lease = integration_idempotency.try_acquire_report_lease(rid, bind=pg_engine)
    assert lease is not None
    try:
        assert integration_idempotency._REPORT_LEASES == set()
        with pg_engine.connect() as probe:
            assert probe.execute(try_sql, params).scalar() is False
            probe.commit()
            held = probe.execute(
                text(
                    "SELECT count(*) FROM pg_locks "
                    "WHERE locktype = 'advisory' AND classid = :ns AND objid = hashtext(:rid)"
                ),
                params,
            ).scalar()
            probe.commit()
            assert held >= 1, "pg_locks 中看不到 advisory 锁：互斥不是数据库级的"
    finally:
        lease.release()

    with pg_engine.connect() as probe:
        assert probe.execute(try_sql, params).scalar() is True
        probe.commit()
        assert probe.execute(unlock_sql, params).scalar() is True
        probe.commit()


# --- BE-1 修复环 1/5：批量清空路径（clear_all_reports_and_issues）同类阻塞删除 ---
# 与单报告路径同一协议：报告级租约 try + 幂等行 FOR UPDATE NOWAIT，busy → 立即 409。
# 「一行都不删」用逐表行数前后比对证明；「立即而非阻塞」用 statement_timeout +
# asyncio.wait_for + elapsed 上界三重判别；租约无残留用 pg_locks 证明。

_CLEAR_ALL_TABLES = (
    Report, AuditIssue, AuditSession, RobotChatMessage, AuditTask, AuditSkillRun,
    IntegrationUploadIdempotency, RuleExecutionLog,
    ExtractedBasicInfo, ExtractedFinancialIndicator, ExtractedNavPerformance,
    ExtractedPortfolio, ExtractedShareChange,
    UFAExtractionRun, UFAFieldValue, UFAReconciliationRun, UFAReconciliationResult,
)


def _table_counts(db):
    # 用裸 count(*) 而非 ORM 全实体 .count()：后者会展开所有映射列，验收库
    # schema 可能落后于模型（如 audit_task.raw_text），逐表计数不应依赖列面。
    # 读后立刻 rollback 释放只读快照事务，避免留 idle-in-transaction。
    counts = {
        m.__tablename__: db.execute(text(f"SELECT count(*) FROM {m.__tablename__}")).scalar()
        for m in _CLEAR_ALL_TABLES
    }
    db.rollback()
    return counts


def _advisory_lock_count(engine, ns):
    with engine.connect() as probe:
        n = probe.execute(
            text("SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' AND classid = :ns"),
            {"ns": ns},
        ).scalar()
        probe.commit()
        return n


async def _clear_all_with_budget(db_b, user):
    """超时包裹下跑同步批量清空；返回 (HTTPException | None, 耗时, 结果)。"""
    db_b.execute(text(f"SET statement_timeout = '{_STATEMENT_TIMEOUT}'"))
    db_b.commit()
    started = time.monotonic()
    try:
        result = await asyncio.wait_for(
            asyncio.to_thread(clear_all_reports_and_issues, db_b, user),
            timeout=_WAIT_TIMEOUT_SEC,
        )
        return None, time.monotonic() - started, result
    except HTTPException as exc:
        return exc, time.monotonic() - started, None


@pytest.mark.parametrize("lease,row_lock", [(True, True), (False, True), (True, False)])
async def test_clear_all_inflight_report_is_immediate_409_not_blocked(
    pg_engine, pg_env, lease, row_lock,
):
    """A 持租约/幂等行锁未提交，B 批量清空必须**立即** 409 REPORT_BUSY，一行都不删。

    三种持锁组合分别判别两层防线：报告级租约 try 与幂等行 FOR UPDATE NOWAIT。
    RED（旧码无探测）：row_lock 变体阻塞在幂等行 DELETE 上直到 statement_timeout
    取消（500）；lease-only 变体无锁可挡 → 竟成功清空。
    """
    factory = pg_env
    db_seed = factory()
    db_b = factory()
    held_lease = lock_a = None
    try:
        user, report, session, record = _seed(db_seed)
        db_seed.expunge_all()
        held_lease, lock_a = _hold_inflight(
            pg_engine, factory, record, lease=lease, row_lock=row_lock,
        )
        before = _table_counts(db_seed)

        exc, elapsed, result = await _clear_all_with_budget(db_b, user)

        _assert_no_fk_violation(exc)
        assert str(report.id) in exc.detail["message"], f"409 未指明 busy report_id: {exc.detail}"
        assert elapsed < _IMMEDIATE_BUDGET_SEC, f"批量清空阻塞了 {elapsed:.2f}s（事件循环自死锁）"
        assert result is None
        db_seed.expire_all()
        after = _table_counts(db_seed)
        assert after == before, f"busy 时竟删了行: {before} -> {after}"
    finally:
        if lock_a is not None:
            _release_inflight(held_lease, lock_a)
        db_b.close()
        db_seed.close()


async def test_clear_all_partial_busy_is_whole_409_no_partial_delete(pg_engine, pg_env):
    """多报告仅其一 busy → 整体 409，不得部分删除（逐表计数前后一致）。"""
    factory = pg_env
    db_seed = factory()
    db_b = factory()
    held_lease = lock_a = None
    try:
        user, busy_report, busy_session, busy_record = _seed(db_seed)
        idle_report = seed_report(
            db_seed, seed_fund(db_seed, code=uuid.uuid4().hex[:6]), status="待审核",
        )
        db_seed.commit()
        db_seed.expunge_all()
        held_lease, lock_a = _hold_inflight(
            pg_engine, factory, busy_record, lease=True, row_lock=True,
        )
        before = _table_counts(db_seed)

        exc, elapsed, result = await _clear_all_with_budget(db_b, user)

        _assert_no_fk_violation(exc)
        assert str(busy_report.id) in exc.detail["message"]
        assert elapsed < _IMMEDIATE_BUDGET_SEC, f"批量清空阻塞了 {elapsed:.2f}s"
        assert result is None
        db_seed.expire_all()
        assert _table_counts(db_seed) == before, "部分删除：busy 报告挡住时不得删任何表"
        assert db_seed.get(Report, busy_report.id) is not None
        assert db_seed.get(Report, idle_report.id) is not None
    finally:
        if lock_a is not None:
            _release_inflight(held_lease, lock_a)
        db_b.close()
        db_seed.close()


async def test_clear_all_without_inflight_succeeds_atomically(pg_engine, pg_env, monkeypatch):
    """无在途流水线 → 批量清空成功且原子（既有语义不变，不得放宽）。"""
    from app.services import report_cleanup

    monkeypatch.setattr(report_cleanup, "clear_redis_task_cache", lambda: None)
    monkeypatch.setattr(report_cleanup, "delete_upload_files", lambda urls: None)
    factory = pg_env
    db = factory()
    try:
        user, report, session, record = _seed(db)
        db.add(AuditIssue(
            report_id=report.id, severity="warning", section="§1",
            title="t", description="d", status="待处理",
        ))
        db.commit()

        result = clear_all_reports_and_issues(db, user)

        assert result["success"] is True
        db.expire_all()
        counts = _table_counts(db)
        for m in _CLEAR_ALL_TABLES:
            if m.__tablename__ == "rule_execution_log":
                continue
            assert counts[m.__tablename__] == 0, f"{m.__tablename__} 未清空"
    finally:
        db.close()


async def test_clear_all_releases_all_leases_no_pg_locks_residual(pg_engine, pg_env, monkeypatch):
    """busy 路径（含先拿到空闲报告租约再遇到后续 busy 报告回滚）与成功路径结束后，
    pg_locks 无残留 advisory 租约（不得泄漏到连接池）。"""
    from app.services import report_cleanup

    monkeypatch.setattr(report_cleanup, "clear_redis_task_cache", lambda: None)
    monkeypatch.setattr(report_cleanup, "delete_upload_files", lambda urls: None)
    factory = pg_env
    db_seed = factory()
    db_b = factory()
    held_lease = lock_a = None
    ns = integration_idempotency.REPORT_LEASE_NAMESPACE
    try:
        # 先建空闲报告，再建 busy 报告，覆盖“先取得空闲租约、遇后续 busy 中止回滚”路径
        user, idle_report, _, _ = _seed(db_seed)
        _, busy_report, _, busy_record = _seed(db_seed)
        db_seed.expunge_all()
        held_lease, lock_a = _hold_inflight(
            pg_engine, factory, busy_record, lease=True, row_lock=True,
        )

        exc, elapsed, _ = await _clear_all_with_budget(db_b, user)
        assert exc is not None and exc.status_code == 409, f"busy 路径应 409，实际 {exc}"
        _release_inflight(held_lease, lock_a)
        held_lease = lock_a = None
        assert _advisory_lock_count(pg_engine, ns) == 0, "busy 路径后残留 advisory 租约"

        db_b.execute(text("SET statement_timeout = 0"))
        db_b.commit()
        result = clear_all_reports_and_issues(db_b, user)
        assert result["success"] is True
        assert _advisory_lock_count(pg_engine, ns) == 0, "成功路径后残留 advisory 租约"
        assert integration_idempotency._REPORT_LEASES == set()
    finally:
        if lock_a is not None:
            _release_inflight(held_lease, lock_a)
        db_b.close()
        db_seed.close()


async def test_report_lease_base_exception_invalidates_pg_connection(pg_engine, pg_env):
    """unlock 遇到 BaseException（如 CancelledError）必须 invalidate 连接，不得把持锁连接放回连接池。"""
    rid = str(uuid.uuid4())
    lease = integration_idempotency.try_acquire_report_lease(rid, bind=pg_engine)
    assert lease is not None

    class _AbortUnlock(BaseException):
        pass

    orig_execute = lease._conn.execute
    invalidated = []
    orig_invalidate = lease._conn.invalidate

    def _boom_execute(*args, **kwargs):
        raise _AbortUnlock("cancelled during unlock")

    def _spy_invalidate():
        invalidated.append(True)
        return orig_invalidate()

    lease._conn.execute = _boom_execute
    lease._conn.invalidate = _spy_invalidate
    with pytest.raises(_AbortUnlock):
        lease.release()
    assert invalidated == [True], "BaseException 必须触发 invalidate() 防止锁随连接池泄漏"
    # 连接被丢弃后，同一 PG 报告必须能立刻重新拿锁
    reacquired = integration_idempotency.try_acquire_report_lease(rid, bind=pg_engine)
    assert reacquired is not None
    reacquired.release()