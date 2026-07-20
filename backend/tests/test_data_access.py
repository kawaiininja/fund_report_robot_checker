import uuid
from datetime import date

import pytest
from fastapi import HTTPException

from app.core.data_access import (
    allowed_fund_codes_for,
    is_unrestricted,
    require_report_access,
)
from app.models.models import Fund, Report, User
from tests.conftest import seed_user


def _seed_fund_report(db, code="000072"):
    fund = Fund(id=uuid.uuid4(), code=code, name=f"基金{code}")
    db.add(fund)
    db.flush()
    report = Report(
        id=uuid.uuid4(),
        fund_id=fund.id,
        report_type="年报",
        period_end=date(2025, 12, 31),
        status="待审核",
    )
    db.add(report)
    db.commit()
    return fund, report


def test_admin_is_unrestricted(db):
    admin = seed_user(db, username="da_admin", role="admin", allowed_fund_codes=[])
    assert is_unrestricted(admin) is True
    assert allowed_fund_codes_for(admin) is None


def test_auditor_empty_allowlist_denies(db):
    auditor = seed_user(db, username="da_aud0", role="auditor", allowed_fund_codes=[])
    assert is_unrestricted(auditor) is False
    assert allowed_fund_codes_for(auditor) == []
    _, report = _seed_fund_report(db, "000072")
    with pytest.raises(HTTPException) as ei:
        require_report_access(db, auditor, report.id)
    assert ei.value.status_code == 403


def test_auditor_allowlist_permits_matching_fund(db):
    auditor = seed_user(
        db, username="da_aud1", role="auditor", allowed_fund_codes=["000072"]
    )
    _, report = _seed_fund_report(db, "000072")
    got = require_report_access(db, auditor, report.id)
    assert got.id == report.id


def test_auditor_allowlist_rejects_other_fund(db):
    auditor = seed_user(
        db, username="da_aud2", role="auditor", allowed_fund_codes=["000001"]
    )
    _, report = _seed_fund_report(db, "000072")
    with pytest.raises(HTTPException) as ei:
        require_report_access(db, auditor, report.id)
    assert ei.value.status_code == 403


def test_missing_report_is_404_not_403(db):
    auditor = seed_user(
        db, username="da_aud3", role="auditor", allowed_fund_codes=["000072"]
    )
    with pytest.raises(HTTPException) as ei:
        require_report_access(db, auditor, uuid.uuid4())
    assert ei.value.status_code == 404
