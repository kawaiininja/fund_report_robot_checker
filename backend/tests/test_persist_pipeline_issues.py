import uuid
from datetime import date
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.core.security import get_current_user
from app.main import app
from app.models.models import AuditIssue, Fund, Report
from app.services.result_aggregator import persist_pipeline_issues
from tests.conftest import seed_user


def _report(db, fund_code="200001"):
    fund = Fund(id=uuid.uuid4(), code=fund_code, name="t")
    db.add(fund)
    db.flush()
    r = Report(
        id=uuid.uuid4(), fund_id=fund.id, report_type="年报",
        period_end=date(2025, 12, 31), status="待复核",
    )
    db.add(r)
    db.commit()
    return r


def _seed_issue(db, report, *, title, issue_source, severity="warning",
                section="s1", description="d1", status="待处理", highlight_pos=None):
    issue = AuditIssue(
        id=uuid.uuid4(),
        report_id=report.id,
        severity=severity,
        section=section,
        title=title,
        description=description,
        status=status,
        issue_source=issue_source,
        highlight_pos=highlight_pos,
    )
    db.add(issue)
    db.commit()
    return issue


def test_diff_mode_does_not_duplicate(db):
    r = _report(db)
    payload = [{
        "severity": "warning", "section": "s1", "title": "t1",
        "description": "d1", "issue_source": "rule", "element_type": "data",
    }]
    n1 = persist_pipeline_issues(db, r.id, payload, mode="diff")
    n2 = persist_pipeline_issues(db, r.id, payload, mode="diff")
    assert n1 == 1 and n2 == 1
    assert db.query(AuditIssue).filter(AuditIssue.report_id == r.id).count() == 1


def test_diff_mode_preserves_handled_status(db):
    r = _report(db)
    payload = [{
        "severity": "warning", "section": "s1", "title": "t1",
        "description": "d1", "issue_source": "rule", "element_type": "data",
    }]
    persist_pipeline_issues(db, r.id, payload, mode="diff")
    issue = db.query(AuditIssue).filter(AuditIssue.report_id == r.id).one()
    issue.status = "已处理"
    db.commit()
    persist_pipeline_issues(db, r.id, payload, mode="diff")
    issue2 = db.query(AuditIssue).filter(AuditIssue.report_id == r.id).one()
    assert issue2.status == "已处理"


def test_replace_mode_clears_all(db):
    r = _report(db)
    persist_pipeline_issues(db, r.id, [{
        "severity": "warning", "section": "s1", "title": "old",
        "description": "d", "issue_source": "rule", "element_type": "data",
    }], mode="diff")
    persist_pipeline_issues(db, r.id, [{
        "severity": "danger", "section": "s2", "title": "new",
        "description": "d2", "issue_source": "rule", "element_type": "data",
    }], mode="replace")
    rows = db.query(AuditIssue).filter(AuditIssue.report_id == r.id).all()
    assert len(rows) == 1 and rows[0].title == "new"


def test_diff_does_not_eliminate_foreign_source_issues(db):
    r = _report(db)
    _seed_issue(db, r, title="t1", issue_source="channel_l")
    _seed_issue(db, r, title="t2", issue_source="manual", description="d2")
    persist_pipeline_issues(db, r.id, [], mode="diff")  # pipeline 本次未检出任何问题
    statuses = {i.issue_source: i.status for i in db.query(AuditIssue).filter_by(report_id=r.id)}
    assert statuses["channel_l"] == "待处理"
    assert statuses["manual"] == "待处理"


def test_diff_still_eliminates_pipeline_owned(db):
    r = _report(db)
    _seed_issue(db, r, title="t1", issue_source="ai_audit")
    persist_pipeline_issues(db, r.id, [], mode="diff")  # pipeline 未再检出 → 已消除
    issue = db.query(AuditIssue).filter_by(report_id=r.id).one()
    assert issue.status == "已消除"


def test_replace_deletes_only_pipeline_owned(db):
    r = _report(db)
    _seed_issue(db, r, title="t1", issue_source="channel_l")
    _seed_issue(db, r, title="t2", issue_source="data_validator", description="d2")
    persist_pipeline_issues(db, r.id, [{
        "severity": "warning", "section": "s1", "title": "new",
        "description": "d3", "issue_source": "rule", "element_type": "data",
    }], mode="replace")
    rows = db.query(AuditIssue).filter(AuditIssue.report_id == r.id).all()
    by_title = {i.title: i for i in rows}
    assert set(by_title) == {"t1", "new"}
    assert by_title["t1"].issue_source == "channel_l"


def test_merge_hit_on_foreign_issue_preserves_provenance(db):
    r = _report(db)
    _seed_issue(db, r, title="t1", issue_source="channel_l", highlight_pos={"start": 1})
    persist_pipeline_issues(db, r.id, [{
        "severity": "warning", "section": "s1", "title": "t1",
        "description": "d1", "issue_source": "ai_audit",
        "highlight_pos": {"start": 999},
    }], mode="diff")
    rows = db.query(AuditIssue).filter(AuditIssue.report_id == r.id).all()
    assert len(rows) == 1
    assert rows[0].issue_source == "channel_l"
    assert rows[0].highlight_pos == {"start": 1}


def test_null_issue_source_survives_diff_and_replace(db):
    # issue_source=NULL 的历史行不在 IN (...) 范围内：diff 不消除、replace 不删除（fail-safe）
    r = _report(db)
    _seed_issue(db, r, title="t1", issue_source=None)
    persist_pipeline_issues(db, r.id, [], mode="diff")
    persist_pipeline_issues(db, r.id, [], mode="replace")
    rows = db.query(AuditIssue).filter(AuditIssue.report_id == r.id).all()
    assert len(rows) == 1
    assert rows[0].issue_source is None
    assert rows[0].status == "待处理"


@pytest.fixture()
def rule_admin_client(db):
    """以 rule_admin 角色访问的 TestClient（用户已入库）"""
    real_user = seed_user(db, username="rule_admin_test", role="rule_admin")

    def _override_get_db():
        try:
            yield db
        finally:
            pass

    mock_user = SimpleNamespace(
        id=real_user.id,
        username=real_user.username,
        display_name=real_user.display_name,
        role=real_user.role,
        is_active=True,
        allowed_fund_codes=getattr(real_user, "allowed_fund_codes", None),
    )
    app.dependency_overrides[get_db] = _override_get_db
    app.dependency_overrides[get_current_user] = lambda: mock_user
    with TestClient(app, raise_server_exceptions=True) as c:
        yield c
    app.dependency_overrides.clear()


@pytest.fixture()
def _stub_pipeline(monkeypatch):
    """避免路由测试真实执行审核 pipeline（BackgroundTasks 在 TestClient 中同步执行）"""
    import app.routers.reports as reports_module
    monkeypatch.setattr(reports_module, "run_audit_pipeline", lambda *a, **k: None)


def test_force_rerun_requires_rule_admin(reviewer_client, db, _stub_pipeline):
    r1 = _report(db)
    # reviewer + force_rerun=false → 允许（不变）
    res = reviewer_client.post(f"/api/reports/{r1.id}/audit", json={"force_rerun": False})
    assert res.status_code == 200
    # reviewer + force_rerun=true → 403 FORCE_RERUN_FORBIDDEN
    res = reviewer_client.post(f"/api/reports/{r1.id}/audit", json={"force_rerun": True})
    assert res.status_code == 403
    assert res.json()["detail"]["code"] == "FORCE_RERUN_FORBIDDEN"

    # reviewer + 缺省 body（force_rerun 缺省）→ 允许（不变）
    r2 = _report(db, fund_code="200002")
    res = reviewer_client.post(f"/api/reports/{r2.id}/audit")
    assert res.status_code == 200


def test_force_rerun_allowed_for_rule_admin(rule_admin_client, db, _stub_pipeline):
    r = _report(db)
    # rule_admin + force_rerun=true → 允许
    res = rule_admin_client.post(f"/api/reports/{r.id}/audit", json={"force_rerun": True})
    assert res.status_code == 200
