"""Phase 1b Task 1: 集成任务状态读模型（端点 #4）契约测试。"""

import json
import uuid
from datetime import datetime, timezone

from app.models.models import AuditSession
from app.routers import tasks as task_store
from app.services import integration_service
from tests.conftest import seed_fund, seed_report


def test_completed_status_overrides_stale_stage_progress(
    db, api_key_client, monkeypatch,
):
    fund = seed_fund(db, code="000001")
    report = seed_report(db, fund)
    task_id = str(uuid.uuid4())
    monkeypatch.setattr(task_store, "_load", lambda _task_id: {
        "task_id": task_id, "report_id": str(report.id), "status": "completed",
        "current_stage": "done", "stages": [{"name": "llm_review", "progress": 0.8}],
        "issues_found": 2, "error": None,
    })
    response = api_key_client.get(f"/api/v1/integration/tasks/{task_id}")
    assert response.status_code == 200
    assert response.json()["result"] == {
        "task_id": task_id, "report_id": str(report.id), "state": "completed",
        "current_stage": "done", "progress_pct": 100, "issues_found": 2,
        "error": None, "poll_hint_sec": 2,
    }


def test_missing_redis_falls_back_and_fund_scope_still_denies(
    db, api_key_client, monkeypatch,
):
    report = seed_report(db, seed_fund(db, code="000001"), status="待复核")
    session = AuditSession(report_id=report.id, operator=api_key_client.user.id)
    db.add(session)
    db.commit()
    monkeypatch.setattr(task_store, "_load", lambda _task_id: None)

    fallback = api_key_client.get(f"/api/v1/integration/tasks/{session.id}")
    assert fallback.status_code == 200
    assert fallback.json()["result"]["state"] == "completed"
    assert fallback.json()["result"]["progress_pct"] == 100

    api_key_client.user.role = "fund_accountant"
    api_key_client.user.allowed_fund_codes = ["999999"]
    db.commit()
    denied = api_key_client.get(f"/api/v1/integration/tasks/{session.id}")
    assert denied.status_code == 403
    assert denied.json()["code"] == "FORBIDDEN_FUND"


def test_progress_pct_monotonic_range_completed_override_and_bounded_error(
    db, api_key_client, monkeypatch,
):
    assert integration_service._task_progress_pct({
        "status": "running",
        "stages": [
            {"name": "preprocess", "progress": 1.0},
            {"name": "parallel_audit", "progress": 0.7},
            {"name": "doc_parse", "progress": 0.1},
        ],
    }) == 81
    assert integration_service._task_progress_pct({
        "status": "running",
        "stages": [{"name": "llm_review", "progress": 1.0}],
    }) == 99

    fund = seed_fund(db, code="000002")
    report = seed_report(db, fund, status="审核中")
    session = AuditSession(
        report_id=report.id,
        operator=api_key_client.user.id,
        completed_at=datetime.now(timezone.utc),
    )
    db.add(session)
    db.commit()

    monkeypatch.setattr(task_store, "_load", lambda _tid: {
        "task_id": str(session.id),
        "report_id": str(report.id),
        "status": "running",
        "current_stage": "llm_review",
        "stages": [{"name": "llm_review", "progress": 0.8}],
        "issues_found": 3,
        "error": "x" * 5000,
    })
    done_resp = api_key_client.get(f"/api/v1/integration/tasks/{session.id}")
    assert done_resp.status_code == 200
    assert done_resp.json()["result"]["state"] == "completed"
    assert done_resp.json()["result"]["progress_pct"] == 100
    assert done_resp.json()["result"]["error"] is None

    session_err = AuditSession(
        report_id=report.id,
        operator=api_key_client.user.id,
        pipeline_failed_at=datetime.now(timezone.utc),
        pipeline_error="e" * 5000,
    )
    db.add(session_err)
    db.commit()
    monkeypatch.setattr(task_store, "_load", lambda _tid: None)
    fail_resp = api_key_client.get(f"/api/v1/integration/tasks/{session_err.id}")
    assert fail_resp.status_code == 200
    assert fail_resp.json()["result"]["state"] == "failed"
    assert len(fail_resp.json()["result"]["error"]) == 4000


def test_tasks_load_rejects_non_dict_and_extra_protects_core_keys(monkeypatch):
    stored = {}

    class _FakeRedis:
        def __init__(self, raw=None):
            self.raw = raw

        def get(self, _key):
            return self.raw

        def set(self, key, val, ex=None):
            stored[key] = json.loads(val)

    monkeypatch.setattr(task_store, "get_redis", lambda: _FakeRedis("[1, 2, 3]"))
    assert task_store._load("tid-list") is None

    monkeypatch.setattr(task_store, "get_redis", lambda: _FakeRedis())
    tid = str(uuid.uuid4())
    task_store.update_task_progress(
        tid,
        "parallel_audit",
        0.7,
        issues_found=5,
        extra={"status": "completed", "report_id": "hijack", "subtask_text": {"status": "ok"}},
        report_id="rep-real",
    )
    payload = stored[task_store._key(tid)]
    assert payload["status"] == "running"
    assert payload["report_id"] == "rep-real"
    assert payload["subtask_text"] == {"status": "ok"}


def test_workbench_progress_returns_completed_when_complete_task_fails_on_real_audit_pipeline(
    db, client, tmp_path, monkeypatch,
):
    """P1B-I14：工作台触发真实审核在 complete_task 抛 Redis 异常时，进度接口仍须返回 completed。"""
    from types import SimpleNamespace
    from docx import Document
    from redis.exceptions import ConnectionError as RedisConnectionError

    from app.core import database as core_db
    from app.core import file_safety
    from app.core.config import settings
    from app.services import (
        audit_pipeline,
        channel_u_service,
        integration_idempotency,
        text_audit_config_service,
    )
    from tests.conftest import _TestingSessionLocal

    docx_path = tmp_path / "workbench_i14.docx"
    doc = Document()
    doc.add_heading("重要提示", level=1)
    doc.add_paragraph("本基金基金管理人保证遵循诚实信用原则。")
    doc.save(docx_path)

    fund = seed_fund(db, code="000014")
    report = seed_report(db, fund, status="待审核")
    report.file_url = str(docx_path)
    db.commit()

    redis_store: dict[str, str] = {}

    class _FakeRedis:
        def get(self, key):
            return redis_store.get(key)

        def set(self, key, val, ex=None):
            redis_store[key] = val
            return True

        def eval(self, _script, _numkeys, key, report_id):
            raw = redis_store.get(key)
            if raw is None:
                return task_store._BACKFILL_KEY_MISSING
            data = json.loads(raw)
            if data.get("report_id"):
                return 0
            data["report_id"] = report_id
            redis_store[key] = json.dumps(data, ensure_ascii=False)
            return 1

    monkeypatch.setattr(settings, "SERVER_ZERO_LLM_MODE", True)
    monkeypatch.setattr(core_db, "SessionLocal", _TestingSessionLocal)
    monkeypatch.setattr(integration_idempotency, "SessionLocal", _TestingSessionLocal)
    monkeypatch.setattr(text_audit_config_service, "SessionLocal", _TestingSessionLocal)
    text_audit_config_service.invalidate()
    monkeypatch.setattr(file_safety, "safe_resolve_upload_path", lambda _url: docx_path)
    monkeypatch.setattr(audit_pipeline, "update_scan_log_stage", lambda *a, **kw: None)
    monkeypatch.setattr(
        channel_u_service,
        "run_channel_u",
        lambda **_kw: SimpleNamespace(issues=[], summary={"rules_total": 0}),
    )
    monkeypatch.setattr(task_store, "get_redis", lambda: _FakeRedis())
    monkeypatch.setattr(
        task_store,
        "complete_task",
        lambda *_a, **_k: (_ for _ in ()).throw(RedisConnectionError("redis down at complete_task")),
    )

    try:
        trigger_resp = client.post(f"/api/reports/{report.id}/audit")
        assert trigger_resp.status_code == 200
        body = trigger_resp.json()
        task_id = body["task_id"]
        assert task_id == body["session_id"]

        # Redis 仍滞留在 running（complete_task 失败未写入）
        assert json.loads(redis_store[task_store._key(task_id)])["status"] == "running"

        # 滞留 running 的 Redis 路径下，工作台进度接口必须由 AuditSession.completed_at 校正为 completed
        progress_stale = client.get(f"/api/tasks/{task_id}/progress")
        assert progress_stale.status_code == 200
        assert progress_stale.json()["status"] == "completed"
        assert progress_stale.json()["current_stage"] == "done"
        assert progress_stale.json()["error"] is None

        # Redis 完全失联 / 键过期时，仍由 AuditSession 降级返回 completed
        redis_store.clear()
        progress_missing = client.get(f"/api/tasks/{task_id}/progress")
        assert progress_missing.status_code == 200
        assert progress_missing.json()["status"] == "completed"
        assert progress_missing.json()["current_stage"] == "done"
        assert progress_missing.json()["error"] is None
    finally:
        text_audit_config_service.invalidate()


def test_workbench_progress_db_fallback_handles_failed_running_and_fund_scope(
    db, unauthenticated_client, monkeypatch,
):
    """P1B-I14：Redis 缺失/陈旧时覆盖 failed（4000字截断）、running 推导与跨基金 403。"""
    from app.core.security import create_access_token
    from tests.conftest import seed_user

    allowed_user = seed_user(db, username="wb-allowed", role="auditor", allowed_fund_codes=["000015"])
    denied_user = seed_user(db, username="wb-denied", role="auditor", allowed_fund_codes=["999999"])
    fund = seed_fund(db, code="000015")

    report_running = seed_report(db, fund, status="审核中")
    session_running = AuditSession(report_id=report_running.id, operator=allowed_user.id)
    report_failed = seed_report(db, fund, status="待审核")
    session_failed = AuditSession(
        report_id=report_failed.id,
        operator=allowed_user.id,
        pipeline_failed_at=datetime.now(timezone.utc),
        pipeline_error="x" * 5000,
    )
    db.add_all([session_running, session_failed])
    db.commit()

    monkeypatch.setattr(task_store, "_load", lambda _tid: None)
    allowed_headers = {
        "Authorization": f"Bearer {create_access_token({'sub': str(allowed_user.id), 'role': allowed_user.role})}",
    }
    denied_headers = {
        "Authorization": f"Bearer {create_access_token({'sub': str(denied_user.id), 'role': denied_user.role})}",
    }

    run_resp = unauthenticated_client.get(
        f"/api/tasks/{session_running.id}/progress", headers=allowed_headers,
    )
    assert run_resp.status_code == 200
    assert run_resp.json()["status"] == "running"

    fail_resp = unauthenticated_client.get(
        f"/api/tasks/{session_failed.id}/progress", headers=allowed_headers,
    )
    assert fail_resp.status_code == 200
    assert fail_resp.json()["status"] == "failed"
    assert len(fail_resp.json()["error"]) == 4000

    # 陈旧 Redis running 同样应被 AuditSession 永久失败终态覆盖
    monkeypatch.setattr(
        task_store,
        "_load",
        lambda _tid: {
            "task_id": str(session_failed.id),
            "report_id": str(report_failed.id),
            "status": "running",
            "current_stage": "parallel_audit",
            "stages": [],
            "issues_found": 0,
            "error": None,
        },
    )
    stale_fail_resp = unauthenticated_client.get(
        f"/api/tasks/{session_failed.id}/progress", headers=allowed_headers,
    )
    assert stale_fail_resp.status_code == 200
    assert stale_fail_resp.json()["status"] == "failed"
    assert len(stale_fail_resp.json()["error"]) == 4000

    forbidden = unauthenticated_client.get(
        f"/api/tasks/{session_running.id}/progress", headers=denied_headers,
    )
    assert forbidden.status_code == 403
    assert forbidden.json()["detail"]["code"] == "FORBIDDEN_FUND"


def test_task_write_paths_do_not_clobber_existing_key_on_redis_read_failure_or_downgrade_completed(
    monkeypatch,
):
    """Redis 读失败时写路径不得用空文档覆盖原键；已完成任务不得被 progress/fail 降级。"""
    import pytest
    from redis.exceptions import ConnectionError as RedisConnectionError

    tid = str(uuid.uuid4())
    existing = {
        "task_id": tid,
        "report_id": "rep-1",
        "status": "completed",
        "current_stage": "done",
        "stages": [{"name": "llm_review", "progress": 1.0}],
        "issues_found": 3,
        "error": None,
    }
    stored = {task_store._key(tid): json.dumps(existing, ensure_ascii=False)}
    set_calls = []

    class _ReadFailingRedis:
        fail_get = True

        def get(self, key):
            if self.fail_get:
                raise RedisConnectionError("redis read timeout")
            return stored.get(key)

        def set(self, key, val, ex=None):
            set_calls.append((key, json.loads(val)))
            stored[key] = val
            return True

    fake = _ReadFailingRedis()
    monkeypatch.setattr(task_store, "get_redis", lambda: fake)

    # 读失败、写正常时：update_task_progress / complete_task / fail_task 均应抛错，绝不覆盖原键
    with pytest.raises(RedisConnectionError):
        task_store.update_task_progress(tid, "parallel_audit", 0.5)
    assert set_calls == []
    assert json.loads(stored[task_store._key(tid)]) == existing

    # 读恢复后：已完成任务不得被 update_task_progress 或 fail_task 降级覆盖
    fake.fail_get = False
    task_store.update_task_progress(tid, "parallel_audit", 0.5)
    task_store.fail_task(tid, "late failure")
    assert set_calls == []
    assert json.loads(stored[task_store._key(tid)])["status"] == "completed"
