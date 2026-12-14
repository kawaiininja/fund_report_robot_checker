"""Phase 1a Task 7: 集成重跑端点 #3 与外部回写端点 #11 测试。

覆盖：force_rerun 403 矩阵（auditor/fund_accountant/reviewer）、level-1
无 force_rerun 放行、rule_admin force 放行、409 AUDIT_IN_PROGRESS、
task_id == str(session.id)、收缩 allowed_fund_codes 后 FORBIDDEN_FUND、
init_task 失败 best-effort、audit_pipeline Redis 故障回滚报告状态；
以及 external-issues 端点 Scope 门禁、CONCURRENT_WRITE 409、审计日志脱敏。
FR-M9：init_task 归属回填以 Lua 读改写 + KEEPTTL 保存，旧快照不得覆盖新快照。
"""

import json
from datetime import datetime, timedelta, timezone

import pytest

from app.core.config import settings
from app.core.security import create_access_token
from app.models.models import AuditIssue, AuditLog, AuditSession, IntegrationApiKey
from app.services import audit_pipeline, extraction_pipeline, integration_idempotency
from app.services.api_key_service import generate_api_key
from tests.conftest import seed_audit_session, seed_fund, seed_report, seed_user
from tests.test_audit_pipeline_c_gate import bind_pipeline_db  # noqa: F401  复用 SessionLocal 绑定夹具

AUDIT_URL = "/api/v1/integration/reports/{report_id}/audit"
EXTERNAL_URL = "/api/v1/integration/reports/{report_id}/external-issues"

SECTION_TEXT = "本基金力争为投资者实现稳健收溢的目标，过往业绩不预示未来表现。"
QUOTE = "本基金力争为投资者实现稳健收溢的目标"

EXTERNAL_PAYLOAD = {
    "issue_source": "huaanwork_typo",
    "sync_mode": "diff",
    "scanned_section_ids": ["sec_1"],
    "agent_run_ref": "endpoint-test",
    "issues": [{
        "external_key": "typo-sec1-001",
        "section_id": "sec_1",
        "severity": "warning",
        "category": "错别字",
        "title": "稳健收溢",
        "quote": QUOTE,
        "original": "收溢",
        "suggestion": "将收溢改为收益",
        "description": "收益误写为收溢",
        "confidence": 0.98,
    }],
}


@pytest.fixture
def fund(db):
    return seed_fund(db, code="040008")


@pytest.fixture
def structured_report(db, fund):
    report = seed_report(db, fund, report_type="年报")
    report.parsed_structure = {"sections": [{
        "id": "sec_1", "title": "管理人报告", "level": 1,
        "full_text": SECTION_TEXT,
    }]}
    db.commit()
    return report


def _bearer(user) -> dict[str, str]:
    token = create_access_token({"sub": str(user.id), "role": user.role})
    return {"Authorization": f"Bearer {token}"}


@pytest.fixture
def scheduled(monkeypatch):
    calls = []

    def fake_schedule(**kwargs):
        calls.append(kwargs)
        return None

    monkeypatch.setattr(audit_pipeline, "schedule_audit_pipeline", fake_schedule)
    return calls


@pytest.fixture
def stub_init_task(monkeypatch):
    calls = []

    def fake_init(task_id, **kwargs):
        calls.append((task_id, kwargs))
        return {}

    monkeypatch.setattr("app.routers.integration.init_task", fake_init)
    return calls


class _RateLimitRedis:
    def eval(self, *args, **kwargs):
        return 1


@pytest.fixture
def writer_redis_ok(monkeypatch):
    fake = type("FakeRedis", (), {
        "set": lambda *args, **kwargs: "OK",
        "eval": lambda *args, **kwargs: 1,
    })()
    monkeypatch.setattr("app.services.external_issue_writer.get_redis", lambda: fake)
    return fake


# ---------------------------------------------------------------------------
# init_task 任务归属回填（内存 Redis 契约 + FR-M9 交错快照）
# ---------------------------------------------------------------------------


class _TaskStoreRedis:
    """任务存储的最小内存 Redis（`eval` 与 `_BACKFILL_REPORT_ID_LUA` 契约同步）。

    - `get`/`set(ex=...)` 覆盖 `_load`/`_save`；
    - `eval` 模拟回填脚本：读取**最新** JSON，仅在 `report_id` 缺失时以 KEEPTTL
      语义写入；键不存在返回 -1、数据损坏返回 -2、已有归属返回 0、已回填返回 1。
    """

    def __init__(self):
        self.values: dict[str, str] = {}
        self.ttls: dict[str, int | None] = {}

    def _key(self, task_id: str) -> str:
        return f"audit:task:{task_id}"

    def put(self, task_id: str, data: dict, *, ttl: int | None) -> None:
        self.values[self._key(task_id)] = json.dumps(data, ensure_ascii=False)
        self.ttls[self._key(task_id)] = ttl

    def decode(self, task_id: str) -> dict:
        return json.loads(self.values[self._key(task_id)])

    def get(self, key):
        return self.values.get(key)

    def set(self, key, value, ex=None, keepttl: bool = False):
        self.values[key] = value
        if keepttl:
            self.ttls.setdefault(key, None)
        else:
            self.ttls[key] = ex
        return True

    def eval(self, _script, _numkeys, key, report_id):
        raw = self.values.get(key)
        if raw is None:
            return -1
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            return -2
        if not isinstance(data, dict):
            return -2
        if data.get("report_id"):
            return 0
        data["report_id"] = report_id
        self.values[key] = json.dumps(data, ensure_ascii=False)
        self.ttls.setdefault(key, None)
        return 1


def test_init_task_writes_and_backfills_report_id(monkeypatch):
    from app.routers import tasks as router_tasks

    fake = _TaskStoreRedis()
    monkeypatch.setattr(router_tasks, "get_redis", lambda: fake)

    created = router_tasks.init_task("t-1", report_id="r-1")
    assert created["report_id"] == "r-1"
    assert fake.decode("t-1")["report_id"] == "r-1"
    assert fake.ttls["audit:task:t-1"] == settings.TASK_PROGRESS_TTL_SECONDS

    fake.put("t-2", {"task_id": "t-2", "status": "running", "stages": []}, ttl=500)
    backfilled = router_tasks.init_task("t-2", report_id="r-2")
    assert backfilled["report_id"] == "r-2"
    assert fake.decode("t-2")["report_id"] == "r-2"
    assert fake.ttls["audit:task:t-2"] == 500, "回填必须 KEEPTTL，不得重置既有租约"

    fake.put("t-3", {"task_id": "t-3", "report_id": "r-old"}, ttl=90)
    router_tasks.init_task("t-3", report_id="r-new")
    assert fake.decode("t-3")["report_id"] == "r-old"

    ownerless = router_tasks.init_task("t-4")
    assert "report_id" not in ownerless
    assert fake.decode("t-4")["status"] == "running"


def test_init_task_backfill_never_overwrites_newer_snapshot_and_keeps_ttl(monkeypatch):
    """FR-M9：旧快照不得整对象覆盖并发写者的新快照，且 KEEPTTL 保留租约。"""
    from app.routers import tasks as router_tasks

    fake = _TaskStoreRedis()
    monkeypatch.setattr(router_tasks, "get_redis", lambda: fake)
    # 旧快照：进入写入前读到、缺 report_id；新快照：并发写者已补上归属与进度。
    stale_snapshot = {"task_id": "t-race", "status": "running", "stages": []}
    fresh_snapshot = {
        "task_id": "t-race",
        "report_id": "r-new",
        "status": "running",
        "current_stage": "doc_parse",
        "stages": [{"name": "doc_parse", "progress": 0.5}],
    }
    fake.put("t-race", fresh_snapshot, ttl=1234)
    monkeypatch.setattr(router_tasks, "_load", lambda _task_id: dict(stale_snapshot))

    router_tasks.init_task("t-race", report_id="r-old")

    stored = fake.decode("t-race")
    assert stored["report_id"] == "r-new", "旧快照回填不得覆盖并发写者的新值"
    assert stored["current_stage"] == "doc_parse"
    assert fake.ttls["audit:task:t-race"] == 1234, "TTL 必须被 KEEPTTL 保留"


# ---------------------------------------------------------------------------
# 端点 #3：force_rerun 门禁矩阵
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("role", ["auditor", "fund_accountant", "reviewer"])
def test_force_rerun_forbidden_below_rule_admin(
    db, unauthenticated_client, fund, structured_report, scheduled, stub_init_task, role
):
    user = seed_user(
        db, username=f"fr-{role}", role=role,
        allowed_fund_codes=["040008"] if role != "reviewer" else None,
    )
    resp = unauthenticated_client.post(
        AUDIT_URL.format(report_id=structured_report.id),
        headers=_bearer(user),
        json={"force_rerun": True},
    )
    assert resp.status_code == 403
    body = resp.json()
    assert body["ok"] is False
    assert body["code"] == "FORCE_RERUN_FORBIDDEN"
    assert scheduled == []
    assert db.query(AuditSession).count() == 0
    db.refresh(structured_report)
    assert structured_report.status == "待审核"


def test_level1_force_rerun_false_allowed(
    db, unauthenticated_client, fund, structured_report, scheduled, stub_init_task
):
    user = seed_user(db, username="audit-level1", role="auditor", allowed_fund_codes=["040008"])
    resp = unauthenticated_client.post(
        AUDIT_URL.format(report_id=structured_report.id), headers=_bearer(user),
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True

    session = db.query(AuditSession).one()
    assert body["result"] == {
        "report_id": str(structured_report.id),
        "task_id": str(session.id),
        "state": "审核中",
    }
    assert len(scheduled) == 1
    handed = dict(scheduled[0])
    lease = handed.pop("lease")
    assert handed == {
        "task_id": str(session.id),
        "report_id": str(structured_report.id),
        "session_id": str(session.id),
        "force_rerun": False,
    }
    # BE-1：请求路径取得的报告级租约必须移交给后台协程释放。
    assert isinstance(lease, integration_idempotency.ReportLease)
    assert lease.report_id == str(structured_report.id)
    assert stub_init_task == [(str(session.id), {"report_id": str(structured_report.id)})]

    db.refresh(structured_report)
    assert structured_report.status == "审核中"
    log = db.query(AuditLog).filter_by(action="trigger_audit").one()
    assert log.target_type == "report"
    assert log.target_id == str(structured_report.id)
    assert log.new_value["force_rerun"] is False


def test_rule_admin_force_rerun_allowed(
    db, unauthenticated_client, fund, structured_report, scheduled, stub_init_task
):
    user = seed_user(db, username="fr-rule-admin", role="rule_admin", allowed_fund_codes=None)
    resp = unauthenticated_client.post(
        AUDIT_URL.format(report_id=structured_report.id),
        headers=_bearer(user),
        json={"force_rerun": True},
    )
    assert resp.status_code == 200
    assert scheduled[0]["force_rerun"] is True
    log = db.query(AuditLog).filter_by(action="trigger_audit").one()
    assert log.new_value["force_rerun"] is True


def test_audit_in_progress_conflict(
    db, unauthenticated_client, fund, structured_report, scheduled, stub_init_task
):
    structured_report.status = "审核中"
    db.commit()
    user = seed_user(db, username="conflict-reviewer", role="reviewer")
    resp = unauthenticated_client.post(
        AUDIT_URL.format(report_id=structured_report.id), headers=_bearer(user),
    )
    assert resp.status_code == 409
    body = resp.json()
    assert body["ok"] is False
    assert body["code"] == "AUDIT_IN_PROGRESS"
    assert scheduled == []
    assert db.query(AuditSession).count() == 0


def test_allowed_fund_codes_shrink_takes_effect_next_request(
    db, unauthenticated_client, fund, structured_report, scheduled, stub_init_task
):
    user = seed_user(db, username="shrink-auditor", role="auditor", allowed_fund_codes=["040008"])
    url = AUDIT_URL.format(report_id=structured_report.id)

    first = unauthenticated_client.post(url, headers=_bearer(user))
    assert first.status_code == 200

    user.allowed_fund_codes = ["999999"]
    db.commit()

    second = unauthenticated_client.post(url, headers=_bearer(user))
    assert second.status_code == 403
    assert second.json()["code"] == "FORBIDDEN_FUND"


def test_init_task_failure_is_best_effort(
    db, unauthenticated_client, fund, structured_report, scheduled, monkeypatch
):
    def _redis_down(*args, **kwargs):
        raise RuntimeError("redis unavailable")

    monkeypatch.setattr("app.routers.integration.init_task", _redis_down)
    user = seed_user(db, username="init-fail-reviewer", role="reviewer")

    resp = unauthenticated_client.post(
        AUDIT_URL.format(report_id=structured_report.id), headers=_bearer(user),
    )
    assert resp.status_code == 200
    assert resp.json()["result"]["state"] == "审核中"
    assert scheduled, "即使 init_task 失败也必须继续调度审核流水线"
    db.refresh(structured_report)
    assert structured_report.status == "审核中"


def test_schedule_failure_rolls_back_report_status(
    db, unauthenticated_client, fund, structured_report, stub_init_task, monkeypatch
):
    """调度异常不得把报告卡在「审核中」：回退待审核并返回 500 包络。"""

    def _schedule_raises(**kwargs):
        raise RuntimeError("event loop unavailable")

    fail_calls = []
    monkeypatch.setattr(audit_pipeline, "schedule_audit_pipeline", _schedule_raises)
    monkeypatch.setattr(
        "app.routers.integration.fail_task",
        lambda task_id, error: fail_calls.append((task_id, error)),
    )
    user = seed_user(db, username="schedule-fail-reviewer", role="reviewer")

    resp = unauthenticated_client.post(
        AUDIT_URL.format(report_id=structured_report.id), headers=_bearer(user),
    )
    assert resp.status_code == 500
    body = resp.json()
    assert body["ok"] is False
    assert body["code"] == "SCHEDULE_FAILED"
    assert "审核中" not in resp.text
    assert fail_calls, "调度失败应 best-effort 写入任务失败状态"
    db.refresh(structured_report)
    assert structured_report.status == "待审核", "调度失败后报告状态不得停留在审核中"
    assert db.query(AuditSession).count() == 0, "未成功调度的会话不得残留为活跃任务"


# ---------------------------------------------------------------------------
# 端点 #3：audit_pipeline Redis 故障回滚（不卡死「审核中」）
# ---------------------------------------------------------------------------


async def test_audit_pipeline_redis_failure_rolls_back_report_status(
    db, bind_pipeline_db, monkeypatch
):
    from app.routers import tasks as router_tasks

    fund = seed_fund(db)
    report = seed_report(db, fund, status="审核中")
    operator = seed_user(db, username="pipe-operator", role="admin")
    session = seed_audit_session(db, report, operator)

    def _redis_down(*args, **kwargs):
        raise RuntimeError("redis unavailable")

    monkeypatch.setattr(router_tasks, "init_task", _redis_down)
    monkeypatch.setattr(router_tasks, "fail_task", _redis_down)

    await audit_pipeline.run_audit_pipeline(
        task_id="task-redis-down",
        report_id=str(report.id),
        session_id=str(session.id),
    )

    db.refresh(report)
    assert report.status == "待审核"


async def test_extraction_pipeline_redis_failure_returns_cleanly(
    db, bind_pipeline_db, monkeypatch
):
    fund = seed_fund(db)
    report = seed_report(db, fund, status="待提取")

    def _redis_down(*args, **kwargs):
        raise RuntimeError("redis unavailable")

    monkeypatch.setattr(extraction_pipeline, "init_task", _redis_down)
    monkeypatch.setattr(extraction_pipeline, "fail_task", _redis_down)

    result = await extraction_pipeline.run_extraction_pipeline(
        "task-extract-redis-down", str(report.id)
    )
    assert result is None
    db.refresh(report)
    assert report.status == "待提取"


def test_unexpected_integration_error_uses_internal_error_envelope():
    from fastapi import APIRouter, FastAPI
    from fastapi.testclient import TestClient

    from app.services.integration_http import IntegrationAPIRoute

    router = APIRouter(route_class=IntegrationAPIRoute)

    @router.get("/unexpected-error")
    async def unexpected_error():
        raise RuntimeError("sensitive database detail")

    app = FastAPI()
    app.include_router(router)
    with TestClient(app, raise_server_exceptions=False) as client:
        resp = client.get("/unexpected-error")

    assert resp.status_code == 500
    assert resp.json() == {
        "ok": False,
        "code": "INTERNAL_ERROR",
        "error": "集成服务内部错误",
    }
    assert "sensitive database detail" not in resp.text


# ---------------------------------------------------------------------------
# 端点 #11：外部回写
# ---------------------------------------------------------------------------


def _seed_write_key(db, user, scopes=("issues:write_external",)):
    raw_key, prefix, digest = generate_api_key()
    key = IntegrationApiKey(
        user_id=user.id,
        name="外部回写",
        key_prefix=prefix,
        key_hash=digest,
        scopes=list(scopes),
        expires_at=datetime.now(timezone.utc) + timedelta(days=30),
        created_by=user.id,
    )
    db.add(key)
    db.commit()
    return raw_key, key


def test_external_issues_requires_write_scope(
    db, unauthenticated_client, fund, structured_report, writer_redis_ok
):
    user = seed_user(db, username="scope-auditor", role="auditor", allowed_fund_codes=["040008"])
    resp = unauthenticated_client.post(
        EXTERNAL_URL.format(report_id=structured_report.id),
        headers=_bearer(user),
        json=EXTERNAL_PAYLOAD,
    )
    assert resp.status_code == 403
    body = resp.json()
    assert body["ok"] is False
    assert body["code"] == "FORBIDDEN_SCOPE"
    assert db.query(AuditIssue).filter_by(report_id=structured_report.id).count() == 0


def test_external_issues_with_scoped_key_writes_and_audits_prefix(
    db, unauthenticated_client, fund, structured_report, writer_redis_ok, monkeypatch
):
    monkeypatch.setattr("app.core.redis_client.get_redis", lambda: _RateLimitRedis())
    user = seed_user(db, username="writer-reviewer", role="reviewer", allowed_fund_codes=None)
    raw_key, key = _seed_write_key(db, user)

    resp = unauthenticated_client.post(
        EXTERNAL_URL.format(report_id=structured_report.id),
        headers={"Authorization": f"Bearer {raw_key}"},
        json=EXTERNAL_PAYLOAD,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["ok"] is True
    assert body["result"]["created"] == 1
    assert body["result"]["reopened"] == 0
    assert body["result"]["rejected"] == []
    assert len(body["result"]["issues"]) == 1
    issue_id = body["result"]["issues"][0]["issue_id"]
    row = db.query(AuditIssue).filter_by(report_id=structured_report.id).one()
    assert issue_id == str(row.id)

    log = db.query(AuditLog).filter_by(action="write_external_issues").one()
    assert log.new_value["key_prefix"] == key.key_prefix
    assert raw_key not in json.dumps(log.new_value, ensure_ascii=False)


def test_external_issues_lock_conflict_returns_409(
    db, unauthenticated_client, fund, structured_report, monkeypatch
):
    fake = type("FakeRedis", (), {"set": lambda *args, **kwargs: None})()
    monkeypatch.setattr("app.services.external_issue_writer.get_redis", lambda: fake)
    user = seed_user(db, username="conflict-writer", role="reviewer", allowed_fund_codes=None)

    resp = unauthenticated_client.post(
        EXTERNAL_URL.format(report_id=structured_report.id),
        headers=_bearer(user),
        json=EXTERNAL_PAYLOAD,
    )
    assert resp.status_code == 409
    body = resp.json()
    assert body["ok"] is False
    assert body["code"] == "CONCURRENT_WRITE"
    assert db.query(AuditIssue).filter_by(report_id=structured_report.id).count() == 0


def test_external_issues_envelope_validation_returns_422(
    db, unauthenticated_client, fund, structured_report, writer_redis_ok
):
    user = seed_user(db, username="envelope-reviewer", role="reviewer", allowed_fund_codes=None)
    resp = unauthenticated_client.post(
        EXTERNAL_URL.format(report_id=structured_report.id),
        headers=_bearer(user),
        json={**EXTERNAL_PAYLOAD, "issue_source": "huaanwork_other"},
    )
    assert resp.status_code == 422
    assert resp.json()["code"] == "INVALID_REQUEST"


def test_external_issues_bool_confidence_rejected_not_422(
    db, unauthenticated_client, fund, structured_report, writer_redis_ok
):
    user = seed_user(db, username="bool-reviewer", role="reviewer", allowed_fund_codes=None)
    payload = {
        **EXTERNAL_PAYLOAD,
        "issues": [{**EXTERNAL_PAYLOAD["issues"][0], "confidence": True}],
    }
    resp = unauthenticated_client.post(
        EXTERNAL_URL.format(report_id=structured_report.id),
        headers=_bearer(user),
        json=payload,
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["result"]["created"] == 0
    assert body["result"]["rejected"][0]["reason"] == "invalid_field"
    assert db.query(AuditIssue).filter_by(report_id=structured_report.id).count() == 0
