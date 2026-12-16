"""BE-1（P1B-I6 / I2 / M5）报告级执行互斥的进程内负例。

**协议边界如实标注**：本文件跑在 SQLite 上，租约走「进程内 per-report 注册表 +
try 语义」降级路径。它只能证明同进程互斥；**跨连接互斥只由
`tests/test_phase1b_pg_report_lease.py` 的真实 PG 负例证明**。
"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException
from sqlalchemy.exc import OperationalError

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
    ScanLog,
    UFAExtractionRun,
    UFAFieldValue,
    UFAReconciliationResult,
    UFAReconciliationRun,
)
from app.services import (
    audit_pipeline,
    extraction_pipeline,
    integration_idempotency,
    integration_service,
    scanner,
)
from app.services.report_cleanup import clear_all_reports_and_issues, delete_single_report
from tests.conftest import _TestingSessionLocal, seed_fund, seed_issue, seed_report, seed_user


def _clear_leases():
    leases = getattr(integration_idempotency, "_REPORT_LEASES", None)
    if leases is not None:
        leases.clear()


@pytest.fixture(autouse=True)
def _bind_sessions(monkeypatch):
    integration_idempotency._IN_FLIGHT_IDEMPOTENT_REPORTS.clear()
    _clear_leases()
    monkeypatch.setattr(integration_idempotency, "SessionLocal", _TestingSessionLocal)
    monkeypatch.setattr("app.core.database.SessionLocal", _TestingSessionLocal)
    yield
    integration_idempotency._IN_FLIGHT_IDEMPOTENT_REPORTS.clear()
    _clear_leases()


def _seed_pending_idempotent_report(db, user, *, status="待提取"):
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
    return report, session, record


@pytest.mark.parametrize("force_rerun", [False, True])
async def test_trigger_audit_conflicts_with_inflight_singleflight(
    db, monkeypatch, force_rerun,
):
    """`待提取` + pending 幂等行 + 在途单飞：#3 必须 409，且不得启动第二条流水线。

    旧码门禁只有 `status == "审核中" and not force_rerun`，`待提取` 直接放行、
    `force_rerun=True` 绕过 409 → 同一报告两条流水线并发写。
    """
    user = seed_user(db, username=f"lease-{uuid.uuid4().hex[:6]}", role="admin")
    report, session, record = _seed_pending_idempotent_report(db, user)

    entered = asyncio.Event()
    release = asyncio.Event()
    executed = []

    async def fake_execute(**kwargs):
        executed.append(kwargs)
        entered.set()
        await release.wait()

    monkeypatch.setattr(integration_idempotency, "_execute_claimed_pipeline", fake_execute)
    scheduled = []
    monkeypatch.setattr(
        audit_pipeline, "schedule_audit_pipeline", lambda **kw: scheduled.append(kw),
    )

    inflight = asyncio.create_task(
        integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id))
    )
    try:
        await asyncio.wait_for(entered.wait(), 5)

        with pytest.raises(HTTPException) as excinfo:
            integration_service.trigger_audit(
                db, user, str(report.id),
                force_rerun=force_rerun,
                init_task_fn=lambda *a, **k: None,
                fail_task_fn=lambda *a, **k: None,
            )
        assert excinfo.value.status_code == 409
        assert excinfo.value.detail["code"] == "REPORT_BUSY"
        assert scheduled == []
        assert len(executed) == 1
    finally:
        release.set()
        await asyncio.wait_for(inflight, 5)


async def test_run_tracked_consumes_non_lock_operational_error(db, monkeypatch):
    """非 55P03 的 OperationalError 必须被消费：写任务失败态 + 回滚报告状态。

    旧码 `_run_tracked` 只有 finally，异常逃到 done callback 被 `set.discard` 丢弃。
    """
    user = seed_user(db, username=f"consume-{uuid.uuid4().hex[:6]}", role="admin")
    report, session, record = _seed_pending_idempotent_report(db, user, status="审核中")

    failed = []
    monkeypatch.setattr(
        "app.routers.tasks.fail_task",
        lambda task_id, error, **kw: failed.append((task_id, error)),
    )

    async def boom(report_id):
        raise OperationalError("SELECT 1", {}, Exception("connection reset"))

    monkeypatch.setattr(integration_idempotency, "claim_and_run_idempotent_pipeline", boom)

    before = set(integration_idempotency._BACKGROUND_TASKS)
    assert integration_idempotency.schedule_idempotent_pipeline(str(report.id)) == "scheduled"
    new_tasks = set(integration_idempotency._BACKGROUND_TASKS) - before
    assert len(new_tasks) == 1
    task = new_tasks.pop()
    await asyncio.wait({task}, timeout=5)

    assert task.done()
    assert task.exception() is None, f"异常逃逸到 done callback: {task.exception()!r}"
    assert failed and failed[0][0] == str(record.task_id)
    db.expire_all()
    assert db.get(Report, report.id).status == "待审核"
    assert integration_idempotency._IN_FLIGHT_IDEMPOTENT_REPORTS == set()


async def test_delete_report_conflicts_with_held_report_lease(db):
    """删除入口必须先 try 租约：被占则 409 REPORT_BUSY，且不得删掉任何子行。"""
    user = seed_user(db, username=f"del-{uuid.uuid4().hex[:6]}", role="admin")
    report, session, record = _seed_pending_idempotent_report(db, user)

    lease = integration_idempotency.try_acquire_report_lease(
        str(report.id), bind=db.get_bind(),
    )
    assert lease is not None
    try:
        with pytest.raises(HTTPException) as excinfo:
            delete_single_report(db, str(report.id), user)
        assert excinfo.value.status_code == 409
        assert excinfo.value.detail["code"] == "REPORT_BUSY"
        assert db.get(Report, report.id) is not None
        assert db.query(IntegrationUploadIdempotency).filter_by(report_id=report.id).count() == 1
    finally:
        lease.release()

    assert delete_single_report(db, str(report.id), user)["success"] is True


@pytest.mark.parametrize("entrypoint", ["scanner", "retry"])
async def test_scanned_pipeline_respects_held_report_lease(db, monkeypatch, entrypoint):
    from app.core import database as core_db
    from app.routers import scan_tasks

    user = seed_user(db, username=f"scan-{uuid.uuid4().hex[:6]}", role="admin")
    report = seed_report(db, seed_fund(db, code=uuid.uuid4().hex[:6]), status="待提取")
    task_id = str(uuid.uuid4())
    params = {"task_id": task_id, "report_id": str(report.id)}
    monkeypatch.setattr(core_db, "engine", db.get_bind())
    monkeypatch.setattr(scanner, "_process_one_file_sync", lambda _file_info: params)
    monkeypatch.setattr(scan_tasks, "log_audit_action", lambda **kwargs: None)
    calls = []

    async def fake_extract(**kwargs):
        calls.append(kwargs)

    monkeypatch.setattr(extraction_pipeline, "run_extraction_pipeline", fake_extract)
    log = None
    if entrypoint == "retry":
        log = ScanLog(
            file_path="", file_name="retry.pdf", file_size=0, status="error",
            file_info_json={},
        )
        db.add(log)
        db.commit()

    async def invoke():
        if entrypoint == "scanner":
            await scanner._process_new_files([{"filename": "scan.pdf"}])
        else:
            await scan_tasks.retry_scan_log(str(log.id), db, user)

    async def drain(before):
        tasks = set(integration_idempotency._BACKGROUND_TASKS) - before
        if tasks:
            await asyncio.gather(*tasks)
        await asyncio.sleep(0)
        await asyncio.sleep(0)

    lease = integration_idempotency.try_acquire_report_lease(
        str(report.id), bind=db.get_bind(),
    )
    assert lease is not None
    try:
        before = set(integration_idempotency._BACKGROUND_TASKS)
        await invoke()
        await drain(before)
        assert calls == []
    finally:
        lease.release()

    if log is not None:
        log.status = "error"
        db.commit()
    before = set(integration_idempotency._BACKGROUND_TASKS)
    await invoke()
    await drain(before)
    assert calls == [{"task_id": task_id, "report_id": str(report.id)}]


async def test_claim_marks_old_row_done_after_new_session_takeover(db, monkeypatch):
    """S2 接管后原 key 重放：旧幂等行退出（done），绝不用旧 task_id 并发审核。"""
    user = seed_user(db, username=f"takeover-{uuid.uuid4().hex[:6]}", role="admin")
    report = seed_report(db, seed_fund(db, code=uuid.uuid4().hex[:6]), status="审核中")
    base = datetime(2026, 12, 14, 10, 0, 0, tzinfo=timezone.utc)
    old = AuditSession(report_id=report.id, operator=user.id, started_at=base)
    new = AuditSession(
        report_id=report.id, operator=user.id, started_at=base + timedelta(seconds=1),
    )
    db.add_all([old, new])
    db.flush()
    record = IntegrationUploadIdempotency(
        user_id=user.id, idempotency_key=uuid.uuid4().hex, file_sha256="b" * 64,
        report_id=report.id, task_id=old.id, dispatch_state="pending",
    )
    db.add(record)
    db.commit()

    executed = []

    async def fake_execute(**kwargs):
        executed.append(kwargs)

    monkeypatch.setattr(integration_idempotency, "_execute_claimed_pipeline", fake_execute)

    result = await integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id))

    assert result == "done"
    assert executed == []
    db.expire_all()
    assert db.get(IntegrationUploadIdempotency, record.id).dispatch_state == "done"


async def test_resume_prefers_active_session_on_identical_transaction_timestamp(
    db, monkeypatch,
):
    """`started_at` 是事务时间戳：同值并列时必须活跃会话优先 + 确定性 tie-breaker。"""
    user = seed_user(db, username=f"order-{uuid.uuid4().hex[:6]}", role="admin")
    report = seed_report(db, seed_fund(db, code=uuid.uuid4().hex[:6]), status="审核中")
    same_ts = datetime(2026, 12, 14, 10, 0, 0, tzinfo=timezone.utc)
    completed = AuditSession(
        report_id=report.id, operator=user.id, started_at=same_ts,
        completed_at=same_ts + timedelta(seconds=5),
    )
    active = AuditSession(report_id=report.id, operator=user.id, started_at=same_ts)
    db.add_all([completed, active])
    db.commit()

    calls = []

    async def fake_audit(task_id, report_id, session_id, **kwargs):
        calls.append((report_id, session_id, kwargs))

    monkeypatch.setattr(extraction_pipeline, "run_audit_pipeline", fake_audit)
    monkeypatch.setattr(extraction_pipeline, "init_task", lambda *a, **k: None)

    resumed = await extraction_pipeline.resume_interrupted_pipelines()
    await asyncio.sleep(0)
    await asyncio.gather(*list(integration_idempotency._BACKGROUND_TASKS))

    assert resumed == {"extract": 0, "audit": 1}
    assert len(calls) == 1
    assert calls[0][1] == str(active.id)
    assert calls[0][2].get("audit_only") is True


# --- BE-1 修复环 1/5：批量清空路径进程内负例（SQLite 降级，仅证明同进程互斥）---

_CLEAR_ALL_TABLES = (
    Report, AuditIssue, AuditSession, RobotChatMessage, AuditTask, AuditSkillRun,
    IntegrationUploadIdempotency, RuleExecutionLog,
    ExtractedBasicInfo, ExtractedFinancialIndicator, ExtractedNavPerformance,
    ExtractedPortfolio, ExtractedShareChange,
    UFAExtractionRun, UFAFieldValue, UFAReconciliationRun, UFAReconciliationResult,
)


def _table_counts(db):
    return {m.__tablename__: db.query(m).count() for m in _CLEAR_ALL_TABLES}


async def test_clear_all_conflicts_with_held_report_lease(db, monkeypatch):
    """批量清空入口必须先 try 租约：被占则 409 REPORT_BUSY，一行都不删（逐表比对）。"""
    from app.services import report_cleanup

    monkeypatch.setattr(report_cleanup, "clear_redis_task_cache", lambda: None)
    monkeypatch.setattr(report_cleanup, "delete_upload_files", lambda urls: None)
    user = seed_user(db, username=f"clr-{uuid.uuid4().hex[:6]}", role="admin")
    # 先建空闲报告、再建 busy 报告，验证途中拿到的空闲租约在 busy 中止后也会释放
    seed_report(db, seed_fund(db, code=uuid.uuid4().hex[:6]), status="待审核")
    report, session, record = _seed_pending_idempotent_report(db, user)
    seed_issue(db, report)
    before = _table_counts(db)

    lease = integration_idempotency.try_acquire_report_lease(
        str(report.id), bind=db.get_bind(),
    )
    assert lease is not None
    try:
        with pytest.raises(HTTPException) as excinfo:
            clear_all_reports_and_issues(db, user)
        assert excinfo.value.status_code == 409
        assert excinfo.value.detail["code"] == "REPORT_BUSY"
        assert str(report.id) in excinfo.value.detail["message"]
        assert _table_counts(db) == before, "busy 时竟删了行"
        # 探测过程中取得的租约必须已释放，只剩外部持有的那把
        assert integration_idempotency._REPORT_LEASES == {str(report.id)}, "探测租约泄漏"
    finally:
        lease.release()

    assert integration_idempotency._REPORT_LEASES == set()
    result = clear_all_reports_and_issues(db, user)
    assert result["success"] is True
    assert db.query(Report).count() == 0
    assert db.query(IntegrationUploadIdempotency).count() == 0


async def test_clear_all_partial_busy_whole_409_no_partial_delete(db):
    """多报告仅其一 busy → 整体 409，不得部分删除（先建空闲再建 busy）。"""
    user = seed_user(db, username=f"clrm-{uuid.uuid4().hex[:6]}", role="admin")
    idle_report = seed_report(db, seed_fund(db, code=uuid.uuid4().hex[:6]), status="待审核")
    seed_issue(db, idle_report)
    busy_report, busy_session, busy_record = _seed_pending_idempotent_report(db, user)
    before = _table_counts(db)

    lease = integration_idempotency.try_acquire_report_lease(
        str(busy_report.id), bind=db.get_bind(),
    )
    assert lease is not None
    try:
        with pytest.raises(HTTPException) as excinfo:
            clear_all_reports_and_issues(db, user)
        assert excinfo.value.status_code == 409
        assert excinfo.value.detail["code"] == "REPORT_BUSY"
        assert str(busy_report.id) in excinfo.value.detail["message"]
        assert _table_counts(db) == before, "部分删除：busy 报告挡住时不得删任何表"
        assert db.get(Report, busy_report.id) is not None
        assert db.get(Report, idle_report.id) is not None
        assert integration_idempotency._REPORT_LEASES == {str(busy_report.id)}
    finally:
        lease.release()


async def test_acquire_execution_lease_reserves_slots_across_concurrent_distinct_reports(db, monkeypatch):
    """请求路径必须原子占槽：连续 3 份不同报告通过后，第 4 份立即 409 REPORT_BUSY。"""
    monkeypatch.setattr(integration_idempotency, "_PIPELINE_SLOT_SEMAPHORE", asyncio.Semaphore(3))
    leases = [
        integration_idempotency.acquire_execution_lease(str(uuid.uuid4()), bind=db.get_bind())
        for _ in range(3)
    ]
    try:
        assert integration_idempotency._PIPELINE_SLOT_SEMAPHORE.locked() is True
        with pytest.raises(HTTPException) as excinfo:
            integration_idempotency.acquire_execution_lease(str(uuid.uuid4()), bind=db.get_bind())
        assert excinfo.value.status_code == 409
        assert excinfo.value.detail["code"] == "REPORT_BUSY"
    finally:
        for lease in leases:
            lease.release()
    assert integration_idempotency._PIPELINE_SLOT_SEMAPHORE.locked() is False


async def test_unkeyed_background_crash_reports_explicit_task_id(db, monkeypatch):
    """无幂等行的后台流水线异常时，_consume_pipeline_exception 必须向 fail_task 传递真实 task_id。"""
    user = seed_user(db, username=f"unkey-{uuid.uuid4().hex[:6]}", role="admin")
    report = seed_report(db, seed_fund(db, code=uuid.uuid4().hex[:6]), status="待提取")
    task_id = str(uuid.uuid4())
    failed = []
    monkeypatch.setattr(
        "app.routers.tasks.fail_task",
        lambda tid, err, **kw: failed.append((tid, err)),
    )

    async def boom_extract(**kwargs):
        raise RuntimeError("unkeyed crash")

    monkeypatch.setattr("app.services.extraction_pipeline.run_extraction_pipeline", boom_extract)

    lease = integration_idempotency.acquire_execution_lease(str(report.id), bind=db.get_bind())
    task = integration_service.schedule_extraction_pipeline(
        task_id=task_id, report_id=str(report.id), session_id=task_id,
        operator_id=str(user.id), lease=lease,
    )
    await asyncio.wait({task}, timeout=5)
    assert task.done() and task.exception() is None
    assert failed and failed[0][0] == task_id
    assert "unkeyed crash" in failed[0][1]


async def test_spawn_report_pipeline_consumes_lease_acquire_error(db, monkeypatch):
    """try_acquire_report_lease 自身抛出异常时，必须经由 _consume_pipeline_exception 消费而非泄漏。"""
    user = seed_user(db, username=f"lease-err-{uuid.uuid4().hex[:6]}", role="admin")
    report = seed_report(db, seed_fund(db, code=uuid.uuid4().hex[:6]), status="审核中")
    session = AuditSession(report_id=report.id, operator=user.id)
    db.add(session)
    db.commit()

    monkeypatch.setattr(
        integration_idempotency,
        "try_acquire_report_lease",
        lambda *a, **kw: (_ for _ in ()).throw(RuntimeError("lease connect failed")),
    )
    failed = []
    monkeypatch.setattr("app.routers.tasks.fail_task", lambda tid, err, **kw: failed.append((tid, err)))

    async def never_runs():
        raise AssertionError("should not run when lease fails")

    task = integration_idempotency.spawn_report_pipeline(
        str(report.id),
        never_runs,
        bind=db.get_bind(),
        task_id=str(session.id),
    )
    await asyncio.wait({task}, timeout=5)
    assert task.done() and task.exception() is None
    db.expire_all()
    assert db.get(Report, report.id).status == "待审核"
    assert failed and failed[0][0] == str(session.id)
    assert "lease connect failed" in failed[0][1]


async def test_retry_scan_log_updates_original_log_status(db, monkeypatch):
    """retry_scan_log 成功与失败分支均必须更新原 ScanLog 状态，避免停留在 pending。"""
    from app.routers import scan_tasks

    user = seed_user(db, username=f"scanlog-{uuid.uuid4().hex[:6]}", role="admin")
    report = seed_report(db, seed_fund(db, code=uuid.uuid4().hex[:6]), status="待提取")
    monkeypatch.setattr(scan_tasks, "log_audit_action", lambda **kwargs: None)

    log_ok = ScanLog(file_path="", file_name="ok.pdf", file_size=0, status="error", file_info_json={})
    log_fail = ScanLog(file_path="", file_name="fail.pdf", file_size=0, status="error", file_info_json={})
    db.add_all([log_ok, log_fail])
    db.commit()

    new_tid = str(uuid.uuid4())
    monkeypatch.setattr(
        "app.services.scanner._process_one_file_sync",
        lambda _info: {"task_id": new_tid, "report_id": str(report.id)},
    )
    monkeypatch.setattr(
        "app.services.scanner.spawn_scanned_pipeline",
        lambda **kwargs: None,
    )
    res_ok = await scan_tasks.retry_scan_log(str(log_ok.id), db, user)
    assert res_ok["status"] == "retrying"
    db.expire_all()
    assert db.get(ScanLog, log_ok.id).status == "sorted"
    assert db.get(ScanLog, log_ok.id).sub_stage == "retried"

    monkeypatch.setattr("app.services.scanner._process_one_file_sync", lambda _info: None)
    res_fail = await scan_tasks.retry_scan_log(str(log_fail.id), db, user)
    assert res_fail["status"] == "failed"
    db.expire_all()
    assert db.get(ScanLog, log_fail.id).status == "error"
    assert db.get(ScanLog, log_fail.id).sub_stage == "retry_failed"