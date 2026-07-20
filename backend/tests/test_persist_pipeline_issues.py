import uuid
from datetime import date

from app.models.models import AuditIssue, Fund, Report
from app.services.result_aggregator import persist_pipeline_issues


def _report(db):
    fund = Fund(id=uuid.uuid4(), code="200001", name="t")
    db.add(fund)
    db.flush()
    r = Report(
        id=uuid.uuid4(), fund_id=fund.id, report_type="年报",
        period_end=date(2025, 12, 31), status="待复核",
    )
    db.add(r)
    db.commit()
    return r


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
