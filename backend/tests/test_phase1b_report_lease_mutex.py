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

from app.models.models import AuditSession, IntegrationUploadIdempotency, Report
from app.services import (
    audit_pipeline,
    extraction_pipeline,
    integration_idempotency,
    integration_service,
)
from app.services.report_cleanup import delete_single_report
from tests.conftest import _TestingSessionLocal, seed_fund, seed_report, seed_user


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