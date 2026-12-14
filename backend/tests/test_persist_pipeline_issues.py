import uuid
from datetime import date

import pytest

from app.models.models import AuditIssue, Fund, Report
from app.services.result_aggregator import persist_pipeline_issues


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
    # merge key 带 issue_source：同形外来行原样保留，新 ai_audit 行并存插入，不跨来源合并
    r = _report(db)
    _seed_issue(db, r, title="t1", issue_source="channel_l", highlight_pos={"start": 1})
    persist_pipeline_issues(db, r.id, [{
        "severity": "warning", "section": "s1", "title": "t1",
        "description": "d1", "issue_source": "ai_audit",
        "highlight_pos": {"start": 999},
    }], mode="diff")
    rows = db.query(AuditIssue).filter(AuditIssue.report_id == r.id).all()
    assert len(rows) == 2
    foreign = next(row for row in rows if row.issue_source == "channel_l")
    inserted = next(row for row in rows if row.issue_source == "ai_audit")
    assert foreign.title == "t1"
    assert foreign.highlight_pos == {"start": 1}
    assert inserted.highlight_pos == {"start": 999}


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


def test_null_source_payload_updates_null_row_in_place(db):
    # FR-M13：同键且双方 issue_source is None 的历史行允许原位更新，不建重复行
    r = _report(db)
    row = _seed_issue(db, r, title="t1", issue_source=None, highlight_pos={"start": 1})
    saved = persist_pipeline_issues(db, r.id, [{
        "severity": "warning", "section": "s1", "title": "t1",
        "description": "d1", "issue_source": None, "element_type": "data",
        "ai_suggestion": "建议修改", "highlight_pos": {"start": 2},
    }], mode="diff")
    rows = db.query(AuditIssue).filter(AuditIssue.report_id == r.id).all()
    assert len(rows) == 1
    assert rows[0].id == row.id
    assert saved == 1
    assert rows[0].issue_source is None
    assert rows[0].status == "待处理"
    assert rows[0].element_type == "data"
    assert rows[0].ai_suggestion == "建议修改"
    assert rows[0].highlight_pos == {"start": 2}


@pytest.mark.parametrize("mode", ["diff", "replace"])
def test_foreign_source_payload_rejected_before_any_mutation(db, mode):
    # FR-M13：非 pipeline-owned 且非 None 的入参直接 ValueError，DB 保持原样
    r = _report(db)
    owned = _seed_issue(db, r, title="t1", issue_source="rule")
    with pytest.raises(ValueError):
        persist_pipeline_issues(db, r.id, [{
            "severity": "warning", "section": "s1", "title": "t1",
            "description": "d1", "issue_source": "manual", "element_type": "text",
        }], mode=mode)
    rows = db.query(AuditIssue).filter(AuditIssue.report_id == r.id).all()
    assert len(rows) == 1
    assert rows[0].id == owned.id
    assert rows[0].status == "待处理"
    assert rows[0].issue_source == "rule"


def test_saved_count_counts_only_actual_creates_and_updates(db):
    r = _report(db)
    first = persist_pipeline_issues(db, r.id, [{
        "severity": "warning", "section": "s1", "title": "t1",
        "description": "d1", "issue_source": "rule", "element_type": "data",
    }], mode="diff")
    assert first == 1  # 新建
    second = persist_pipeline_issues(db, r.id, [{
        "severity": "warning", "section": "s1", "title": "t1",
        "description": "d1", "issue_source": "rule", "element_type": "data",
    }, {
        "severity": "danger", "section": "s2", "title": "t2",
        "description": "d2", "issue_source": "ai_audit", "element_type": "text",
    }], mode="diff")
    assert second == 2  # 1 更新 + 1 新建
    replaced = persist_pipeline_issues(db, r.id, [{
        "severity": "info", "section": "s3", "title": "t3",
        "description": "d3", "issue_source": "banned_word", "element_type": "text",
    }], mode="replace")
    assert replaced == 1  # replace 全量重建
    assert db.query(AuditIssue).filter(AuditIssue.report_id == r.id).count() == 1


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
