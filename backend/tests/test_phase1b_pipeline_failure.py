"""BE-3（P1B-I7）：流水线持久失败终态、任务状态严格单调性与有限瞬时重试测试。"""

from __future__ import annotations

import asyncio
import uuid
from datetime import datetime, timedelta, timezone

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError, ResponseError as RedisResponseError
from sqlalchemy.exc import OperationalError

from app.models.models import AuditSession, IntegrationUploadIdempotency, Report
from app.routers import tasks as task_store
from app.services import (
    audit_pipeline,
    extraction_pipeline,
    integration_idempotency,
    integration_service,
)
from tests.conftest import _TestingSessionLocal, seed_fund, seed_report


@pytest.fixture
def isolated_env(monkeypatch):
    tasks_mem: dict[str, dict] = {}
    integration_idempotency._IN_FLIGHT_IDEMPOTENT_REPORTS.clear()
    integration_idempotency._REPORT_LEASES.clear()
    monkeypatch.setattr(integration_idempotency, "_PIPELINE_SLOT_SEMAPHORE", asyncio.Semaphore(3))
    monkeypatch.setattr(integration_idempotency, "SessionLocal", _TestingSessionLocal)
    monkeypatch.setattr("app.core.database.SessionLocal", _TestingSessionLocal)
    monkeypatch.setattr(task_store, "_load", lambda tid: tasks_mem.get(str(tid)))
    monkeypatch.setattr(task_store, "_save", lambda tid, payload: tasks_mem.__setitem__(str(tid), dict(payload)))
    redis_stub = type("RedisStub", (), {"eval": lambda self, *args: task_store._BACKFILL_KEY_MISSING})()
    monkeypatch.setattr(task_store, "get_redis", lambda: redis_stub)
    monkeypatch.setattr(extraction_pipeline, "update_scan_log_stage", lambda *a, **kw: None)
    monkeypatch.setattr(audit_pipeline, "update_scan_log_stage", lambda *a, **kw: None)
    yield tasks_mem
    integration_idempotency._IN_FLIGHT_IDEMPOTENT_REPORTS.clear()
    integration_idempotency._REPORT_LEASES.clear()


def _seed_idempotent(db, user, *, status="待提取", file_url="/uploads/missing-nonexistent.docx"):
    fund = seed_fund(db, code=uuid.uuid4().hex[:6])
    report = seed_report(db, fund, status=status)
    report.file_url = file_url
    session = AuditSession(report_id=report.id, operator=user.id)
    db.add(session)
    db.flush()
    record = IntegrationUploadIdempotency(
        user_id=user.id,
        idempotency_key=uuid.uuid4().hex,
        file_sha256="b" * 64,
        report_id=report.id,
        task_id=session.id,
        dispatch_state="pending",
    )
    db.add(record)
    db.commit()
    return report, session, record


async def test_extraction_permanent_failure_persists_terminal_state_and_survives_redis_eviction(
    db, api_key_client, isolated_env, monkeypatch,
):
    from app.core import file_safety

    report, session, record = _seed_idempotent(db, api_key_client.user, status="待提取")
    monkeypatch.setattr(
        file_safety, "safe_resolve_upload_path",
        lambda _url: (_ for _ in ()).throw(RuntimeError("docx parse boom")),
    )

    outcome = await integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id))
    assert outcome == "ran"

    db.expire_all()
    fresh_session = db.get(AuditSession, session.id)
    fresh_record = db.get(IntegrationUploadIdempotency, record.id)
    assert fresh_session.pipeline_failed_at is not None
    assert fresh_session.pipeline_error
    assert fresh_record.dispatch_state == "done"

    # 真实移除 Redis 任务键，模拟 24h TTL 过期或 Redis 重启淘汰。
    isolated_env.clear()
    resp = api_key_client.get(f"/api/v1/integration/tasks/{session.id}")
    assert resp.status_code == 200
    body = resp.json()["result"]
    assert body["state"] == "failed"
    assert body["error"]

    # 已进入持久终态的幂等行不再无限重投。
    assert await integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id)) == "done"


async def test_audit_permanent_failure_persists_terminal_state_and_marks_done(
    db, api_key_client, isolated_env, monkeypatch,
):
    report, session, record = _seed_idempotent(db, api_key_client.user, status="审核中")
    monkeypatch.setattr(
        audit_pipeline, "_read_channel_flags",
        lambda _db: (_ for _ in ()).throw(ValueError("bad rule snapshot")),
    )

    outcome = await integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id))
    assert outcome == "ran"

    db.expire_all()
    fresh_session = db.get(AuditSession, session.id)
    fresh_record = db.get(IntegrationUploadIdempotency, record.id)
    assert fresh_session.pipeline_failed_at is not None
    assert "bad rule snapshot" in (fresh_session.pipeline_error or "")
    assert fresh_record.dispatch_state == "done"

    isolated_env.clear()
    resp = api_key_client.get(f"/api/v1/integration/tasks/{session.id}")
    assert resp.status_code == 200
    assert resp.json()["result"]["state"] == "failed"
    assert "bad rule snapshot" in resp.json()["result"]["error"]


async def test_redis_unavailable_during_failure_still_persists_failed_task_status(
    db, api_key_client, isolated_env, monkeypatch,
):
    report, session, record = _seed_idempotent(db, api_key_client.user, status="审核中")
    monkeypatch.setattr(
        audit_pipeline, "_read_channel_flags",
        lambda _db: (_ for _ in ()).throw(RuntimeError("audit channel exploded")),
    )
    monkeypatch.setattr(
        task_store, "fail_task",
        lambda *_a, **_k: (_ for _ in ()).throw(ConnectionError("redis down")),
    )

    await integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id))

    db.expire_all()
    fresh_session = db.get(AuditSession, session.id)
    assert fresh_session.pipeline_failed_at is not None
    assert "audit channel exploded" in (fresh_session.pipeline_error or "")
    assert db.get(IntegrationUploadIdempotency, record.id).dispatch_state == "done"

    isolated_env.clear()
    resp = api_key_client.get(f"/api/v1/integration/tasks/{session.id}")
    assert resp.status_code == 200
    assert resp.json()["result"]["state"] == "failed"
    assert "audit channel exploded" in resp.json()["result"]["error"]


async def test_failed_task_status_is_strictly_monotonic(db, api_key_client, isolated_env, monkeypatch):
    report, session_1, record = _seed_idempotent(db, api_key_client.user, status="审核中")
    monkeypatch.setattr(
        audit_pipeline, "_read_channel_flags",
        lambda _db: (_ for _ in ()).throw(RuntimeError("terminal s1 failure")),
    )
    await integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id))

    # 即使陈旧 Redis 键仍显示 running，也不得从 failed 倒退。
    isolated_env[str(session_1.id)] = {
        "task_id": str(session_1.id),
        "report_id": str(report.id),
        "status": "running",
        "current_stage": "rule_check",
        "stages": [{"name": "rule_check", "progress": 0.5}],
        "issues_found": 0,
        "error": None,
    }
    stale_resp = api_key_client.get(f"/api/v1/integration/tasks/{session_1.id}")
    assert stale_resp.status_code == 200
    assert stale_resp.json()["result"]["state"] == "failed"
    assert "terminal s1 failure" in stale_resp.json()["result"]["error"]

    # 后续新会话 S2 跑通同一报告后，S1 的失败终态也绝不能变成 completed。
    session_2 = AuditSession(
        report_id=report.id,
        operator=api_key_client.user.id,
        completed_at=datetime.now(timezone.utc),
    )
    report.status = "审核完成"
    db.add(session_2)
    db.commit()
    isolated_env.clear()

    s1_after_s2 = api_key_client.get(f"/api/v1/integration/tasks/{session_1.id}")
    assert s1_after_s2.status_code == 200
    assert s1_after_s2.json()["result"]["state"] == "failed"
    assert "terminal s1 failure" in s1_after_s2.json()["result"]["error"]

    s2_resp = api_key_client.get(f"/api/v1/integration/tasks/{session_2.id}")
    assert s2_resp.status_code == 200
    assert s2_resp.json()["result"]["state"] == "completed"


def test_redis_errors_are_transient_without_classifying_arbitrary_runtime_errors():
    assert integration_idempotency.is_transient_pipeline_error(RedisConnectionError("redis down"))
    wrapped = RuntimeError("redis unavailable")
    wrapped.__cause__ = RedisConnectionError("redis down")
    assert integration_idempotency.is_transient_pipeline_error(wrapped)
    assert not integration_idempotency.is_transient_pipeline_error(RedisResponseError("bad Lua"))
    assert not integration_idempotency.is_transient_pipeline_error(RuntimeError("business rule failed"))


async def test_redis_outage_stays_retryable_and_same_idempotency_key_can_recover(
    db, api_key_client, isolated_env, monkeypatch,
):
    monkeypatch.setattr(integration_idempotency, "_TRANSIENT_RETRY_BACKOFF_SECONDS", (0.0, 0.0))
    report, session, record = _seed_idempotent(db, api_key_client.user, status="待提取")
    attempts = {"n": 0}

    async def redis_down(**kwargs):
        attempts["n"] += 1
        raise RuntimeError("无法连接 Redis") from RedisConnectionError("redis down")

    monkeypatch.setattr(integration_idempotency, "_execute_claimed_pipeline", redis_down)
    assert await integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id)) == "ran"
    assert attempts["n"] == 1 + integration_idempotency._TRANSIENT_RETRY_MAX_ATTEMPTS

    db.expire_all()
    assert db.get(AuditSession, session.id).pipeline_failed_at is None
    assert db.get(IntegrationUploadIdempotency, record.id).dispatch_state == "pending"

    async def recovered(**kwargs):
        attempts["n"] += 1
        with _TestingSessionLocal() as recovered_db:
            recovered_report = recovered_db.get(Report, report.id)
            recovered_session = recovered_db.get(AuditSession, session.id)
            recovered_report.status = "待复核"
            recovered_session.completed_at = datetime.now(timezone.utc)
            recovered_db.commit()

    monkeypatch.setattr(integration_idempotency, "_execute_claimed_pipeline", recovered)
    assert await integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id)) == "ran"
    assert attempts["n"] == 2 + integration_idempotency._TRANSIENT_RETRY_MAX_ATTEMPTS
    db.expire_all()
    assert db.get(IntegrationUploadIdempotency, record.id).dispatch_state == "done"
    assert db.get(AuditSession, session.id).pipeline_failed_at is None


async def test_transient_error_retries_bounded_within_lease_and_respects_takeover(
    db, api_key_client, isolated_env, monkeypatch,
):
    monkeypatch.setattr(integration_idempotency, "_TRANSIENT_RETRY_BACKOFF_SECONDS", (0.0, 0.0), raising=False)
    # (a) 瞬时 OperationalError 退避重试，第 3 次成功且始终持租约
    r1, s1, rec1 = _seed_idempotent(db, api_key_client.user, status="待提取")
    attempts_a = {"n": 0, "lease_held": []}

    async def transient_then_ok(**kwargs):
        attempts_a["n"] += 1
        attempts_a["lease_held"].append(str(r1.id) in integration_idempotency._REPORT_LEASES)
        if attempts_a["n"] < 3:
            raise OperationalError("SELECT", {}, Exception("transient deadlock"))
        with _TestingSessionLocal() as fix_db:
            rep = fix_db.get(Report, r1.id)
            ses = fix_db.get(AuditSession, s1.id)
            rep.status = "待复核"
            ses.completed_at = datetime.now(timezone.utc)
            fix_db.commit()

    monkeypatch.setattr(integration_idempotency, "_execute_claimed_pipeline", transient_then_ok)
    assert await integration_idempotency.claim_and_run_idempotent_pipeline(str(r1.id)) == "ran"
    assert attempts_a["n"] == 3
    assert attempts_a["lease_held"] == [True, True, True]
    db.expire_all()
    assert db.get(AuditSession, s1.id).pipeline_failed_at is None
    assert db.get(IntegrationUploadIdempotency, rec1.id).dispatch_state == "done"

    # (b) 瞬时错误耗尽后停止并写持久失败终态
    r2, s2, rec2 = _seed_idempotent(db, api_key_client.user, status="待提取")
    attempts_b = {"n": 0}

    async def always_transient(**kwargs):
        attempts_b["n"] += 1
        raise OperationalError("SELECT", {}, Exception("persistent pg outage"))

    monkeypatch.setattr(integration_idempotency, "_execute_claimed_pipeline", always_transient)
    await integration_idempotency.claim_and_run_idempotent_pipeline(str(r2.id))
    assert attempts_b["n"] == 1 + integration_idempotency._TRANSIENT_RETRY_MAX_ATTEMPTS
    db.expire_all()
    assert db.get(AuditSession, s2.id).pipeline_failed_at is not None
    assert db.get(IntegrationUploadIdempotency, rec2.id).dispatch_state == "done"

    # (c) 永久错误零重试，立即写失败终态
    r3, s3, rec3 = _seed_idempotent(db, api_key_client.user, status="待提取")
    attempts_c = {"n": 0}

    async def permanent_boom(**kwargs):
        attempts_c["n"] += 1
        raise FileNotFoundError("upload file missing")

    monkeypatch.setattr(integration_idempotency, "_execute_claimed_pipeline", permanent_boom)
    await integration_idempotency.claim_and_run_idempotent_pipeline(str(r3.id))
    assert attempts_c["n"] == 1
    db.expire_all()
    assert db.get(AuditSession, s3.id).pipeline_failed_at is not None
    assert db.get(IntegrationUploadIdempotency, rec3.id).dispatch_state == "done"

    # (d) 重试前被新会话接管 → 立即中止重试并放弃恢复权
    r4, s4, rec4 = _seed_idempotent(db, api_key_client.user, status="待提取")
    attempts_d = {"n": 0}

    async def takeover_on_first(**kwargs):
        attempts_d["n"] += 1
        with _TestingSessionLocal() as takeover_db:
            takeover_db.add(AuditSession(
                report_id=r4.id,
                operator=api_key_client.user.id,
                started_at=datetime.now(timezone.utc) + timedelta(seconds=5),
            ))
            takeover_db.commit()
        raise OperationalError("SELECT", {}, Exception("transient during takeover"))

    monkeypatch.setattr(integration_idempotency, "_execute_claimed_pipeline", takeover_on_first)
    assert await integration_idempotency.claim_and_run_idempotent_pipeline(str(r4.id)) == "done"
    assert attempts_d["n"] == 1
    db.expire_all()
    assert db.get(IntegrationUploadIdempotency, rec4.id).dispatch_state == "done"


async def test_early_stage_missing_file_persists_session_failure_and_closes_idempotency(
    db, api_key_client, isolated_env, monkeypatch
):
    """Stage 1 文件不存在早期失败必须走统一异常出口：写 session 终态、关闭幂等行并回滚状态。"""
    report, session, rec = _seed_idempotent(
        db, api_key_client.user, status="审核中", file_url="/uploads/nonexistent-phase1b.pdf"
    )
    # 模拟 Redis 完全不可用：进度写入应安全降级，不影响缺失文件错误落库
    monkeypatch.setattr(task_store, "_save", lambda *a, **kw: (_ for _ in ()).throw(RedisConnectionError("down")))

    await audit_pipeline.run_audit_pipeline(
        task_id=str(session.id),
        report_id=str(report.id),
        session_id=str(session.id),
    )

    db.expire_all()
    assert db.get(Report, report.id).status == "待审核"
    saved_session = db.get(AuditSession, session.id)
    assert saved_session.pipeline_failed_at is not None
    assert "文件不存在" in (saved_session.pipeline_error or "")
    assert db.get(IntegrationUploadIdempotency, rec.id).dispatch_state == "done"


async def test_redis_exhaustion_rolls_back_auditing_report_status(
    db, api_key_client, isolated_env, monkeypatch
):
    """Redis  retries 耗尽且报告处于 审核中 时，需回滚为 待审核 同时保留幂等恢复权。"""
    report, session, rec = _seed_idempotent(db, api_key_client.user, status="审核中")

    async def redis_down(**kwargs):
        raise RedisConnectionError("redis down")

    monkeypatch.setattr(integration_idempotency, "_execute_claimed_pipeline", redis_down)
    res = await integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id))
    assert res == "ran"

    db.expire_all()
    assert db.get(Report, report.id).status == "待审核"
    assert db.get(IntegrationUploadIdempotency, rec.id).dispatch_state == "pending"
    assert db.get(AuditSession, session.id).pipeline_failed_at is None


def test_latest_session_ordering_prefers_newer_completed_over_older_abandoned(db, api_key_client):
    """新完成的会话 S2（started_at 更新）必须排在历史上被遗弃的未完成 S1 之前。"""
    report = seed_report(db, seed_fund(db, code=uuid.uuid4().hex[:6]), status="待复核")
    t0 = datetime(2026, 12, 14, 9, 0, 0, tzinfo=timezone.utc)
    s1_abandoned = AuditSession(report_id=report.id, operator=api_key_client.user.id, started_at=t0)
    s2_completed = AuditSession(
        report_id=report.id,
        operator=api_key_client.user.id,
        started_at=t0 + timedelta(minutes=10),
        completed_at=t0 + timedelta(minutes=11),
    )
    db.add_all([s1_abandoned, s2_completed])
    db.commit()

    ordered = (
        db.query(AuditSession)
        .filter(AuditSession.report_id == report.id)
        .order_by(*integration_idempotency.latest_session_ordering())
        .all()
    )
    assert ordered[0].id == s2_completed.id


async def test_manual_trigger_and_submit_review_close_pending_idempotency(
    db, api_key_client, isolated_env, monkeypatch
):
    """手工重审与提交复核均必须关闭遗留 pending 幂等行，防旧恢复权复活。"""
    from types import SimpleNamespace
    from app.routers import reports as reports_router

    report_1, _, rec_1 = _seed_idempotent(db, api_key_client.user, status="待审核")
    monkeypatch.setattr(audit_pipeline, "schedule_audit_pipeline", lambda **kw: None)
    integration_service.trigger_audit(
        db, api_key_client.user, str(report_1.id),
        init_task_fn=lambda *a, **k: None,
    )
    db.expire_all()
    assert db.get(IntegrationUploadIdempotency, rec_1.id).dispatch_state == "done"

    report_1b, _, rec_1b = _seed_idempotent(db, api_key_client.user, status="待审核")
    await reports_router.trigger_audit(
        report_id=str(report_1b.id),
        request=SimpleNamespace(client=SimpleNamespace(host="127.0.0.1")),
        background_tasks=None,
        body=None,
        db=db,
        current_user=api_key_client.user,
    )
    db.expire_all()
    assert db.get(IntegrationUploadIdempotency, rec_1b.id).dispatch_state == "done"

    report_2, _, rec_2 = _seed_idempotent(db, api_key_client.user, status="待复核")
    monkeypatch.setattr(reports_router, "log_action", lambda *a, **k: None)
    await reports_router.submit_review(
        report_id=str(report_2.id),
        body=SimpleNamespace(reviewer="r", conclusion="通过", comment="ok"),
        request=SimpleNamespace(client=SimpleNamespace(host="127.0.0.1")),
        db=db,
        current_user=api_key_client.user,
    )
    db.expire_all()
    assert db.get(IntegrationUploadIdempotency, rec_2.id).dispatch_state == "done"


async def test_claim_retry_reconnects_dropped_lock_db(db, api_key_client, isolated_env, monkeypatch):
    """重试刷新期间 lock_db 遇到瞬时掉线 OperationalError 时，应安全重连并完成重投。"""
    monkeypatch.setattr(integration_idempotency, "_TRANSIENT_RETRY_BACKOFF_SECONDS", (0.0,))
    report, session, rec = _seed_idempotent(db, api_key_client.user, status="待提取")

    first_session = _TestingSessionLocal()
    orig_expire = first_session.expire_all
    reopened = {"n": 0}

    def broken_expire():
        reopened["n"] += 1
        if reopened["n"] == 1:
            raise OperationalError("ROLLBACK", {}, Exception("connection closed"))
        orig_expire()

    first_session.expire_all = broken_expire
    sessions = iter([first_session, _TestingSessionLocal()])
    monkeypatch.setattr(integration_idempotency, "SessionLocal", lambda: next(sessions, _TestingSessionLocal()))

    attempts = {"n": 0}

    async def transient_then_done(**kwargs):
        attempts["n"] += 1
        if attempts["n"] == 1:
            raise OperationalError("SELECT", {}, Exception("transient deadlock"))
        with _TestingSessionLocal() as ok_db:
            ok_db.get(Report, report.id).status = "待复核"
            ok_db.get(AuditSession, session.id).completed_at = datetime.now(timezone.utc)
            ok_db.commit()

    monkeypatch.setattr(integration_idempotency, "_execute_claimed_pipeline", transient_then_done)
    assert await integration_idempotency.claim_and_run_idempotent_pipeline(str(report.id)) == "ran"
    assert attempts["n"] == 2
    assert reopened["n"] >= 1
    db.expire_all()
    assert db.get(IntegrationUploadIdempotency, rec.id).dispatch_state == "done"
