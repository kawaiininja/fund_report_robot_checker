import uuid
from datetime import date

from app.core.security import get_current_user
from app.main import app
from app.models.models import Fund, Report
from fastapi.testclient import TestClient
from tests.conftest import seed_user


def test_auditor_cannot_get_foreign_report(db):
    fund_ok = Fund(id=uuid.uuid4(), code="100001", name="可见")
    fund_no = Fund(id=uuid.uuid4(), code="100002", name="不可见")
    db.add_all([fund_ok, fund_no])
    db.flush()
    r_no = Report(
        id=uuid.uuid4(),
        fund_id=fund_no.id,
        report_type="年报",
        period_end=date(2025, 12, 31),
        status="待审核",
    )
    db.add(r_no)
    user = seed_user(
        db, username="api_aud", role="auditor", allowed_fund_codes=["100001"]
    )
    db.commit()

    def _db():
        yield db

    mock = type("U", (), {
        "id": user.id,
        "username": user.username,
        "display_name": user.display_name,
        "role": user.role,
        "is_active": True,
        "allowed_fund_codes": user.allowed_fund_codes,
    })()
    app.dependency_overrides.clear()
    from app.core.database import get_db
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: mock
    with TestClient(app) as c:
        res = c.get(f"/api/reports/{r_no.id}")
    app.dependency_overrides.clear()
    assert res.status_code == 403
