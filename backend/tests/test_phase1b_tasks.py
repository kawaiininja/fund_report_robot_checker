"""Phase 1b Task 1: 集成任务状态读模型（端点 #4）契约测试。"""

import uuid
from app.models.models import AuditSession
from app.routers import tasks as task_store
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
