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
