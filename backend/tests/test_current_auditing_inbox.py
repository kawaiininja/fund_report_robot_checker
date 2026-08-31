import uuid
from datetime import date, datetime, timedelta, timezone

from app.models.models import AuditSession, Fund, Report


def _fund_report(db, status, created_delta_days, code="000001"):
    fund = db.query(Fund).filter(Fund.code == code).first()
    if not fund:
        fund = Fund(id=uuid.uuid4(), code=code, name="测")
        db.add(fund)
        db.flush()
    r = Report(
        id=uuid.uuid4(),
        fund_id=fund.id,
        report_type="年报",
        period_end=date(2025, 12, 31),
        status=status,
        created_at=datetime.now(timezone.utc) - timedelta(days=created_delta_days),
    )
    db.add(r)
    db.commit()
    return r


def test_prefers_oldest_pending_review_not_auditing(client, db):
    auditing = _fund_report(db, "审核中", 0)
    older = _fund_report(db, "待复核", 5)
    newer = _fund_report(db, "待复核", 1)
    res = client.get("/api/reports/current-auditing")
    body = res.json()
    assert body["report_id"] == str(older.id)
    assert body["pending_review_count"] == 2
    assert body["in_progress_count"] == 1
    assert body["report_id"] != str(auditing.id)
    assert body["report_id"] != str(newer.id)


def test_empty_inbox_still_returns_in_progress(client, db):
    _fund_report(db, "审核中", 0)
    res = client.get("/api/reports/current-auditing")
    assert res.json()["report_id"] is None
    assert res.json()["in_progress_count"] == 1
    assert res.json()["pending_review_count"] == 0
