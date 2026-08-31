"""Issue / upload / workbench entry-point fund-scope API tests."""
import csv
import io
import uuid
from datetime import date
from types import SimpleNamespace

from docx import Document
from fastapi.testclient import TestClient

from app.core.database import get_db
from app.core.security import get_current_user
from app.main import app
from app.models.models import Fund, Report
from tests.conftest import seed_issue, seed_user


def _restricted_client(db, allowed_codes: list[str]) -> TestClient:
    user = seed_user(
        db, username=f"aud_{allowed_codes[0]}", role="auditor", allowed_fund_codes=allowed_codes
    )

    def _db():
        yield db

    mock = SimpleNamespace(
        id=user.id,
        username=user.username,
        display_name=user.display_name,
        role=user.role,
        is_active=True,
        allowed_fund_codes=user.allowed_fund_codes,
    )
    app.dependency_overrides[get_db] = _db
    app.dependency_overrides[get_current_user] = lambda: mock
    return TestClient(app)


def _seed_two_fund_reports(db):
    fund_ok = Fund(id=uuid.uuid4(), code="100001", name="可见")
    fund_no = Fund(id=uuid.uuid4(), code="100002", name="不可见")
    db.add_all([fund_ok, fund_no])
    db.flush()
    r_ok = Report(
        id=uuid.uuid4(),
        fund_id=fund_ok.id,
        report_type="年报",
        period_end=date(2025, 12, 31),
        status="待审核",
    )
    r_no = Report(
        id=uuid.uuid4(),
        fund_id=fund_no.id,
        report_type="年报",
        period_end=date(2025, 12, 31),
        status="待审核",
    )
    db.add_all([r_ok, r_no])
    db.flush()
    issue_ok = seed_issue(db, r_ok, title="可见问题")
    issue_no = seed_issue(db, r_no, title="不可见问题")
    db.commit()
    return fund_ok, fund_no, r_ok, r_no, issue_ok, issue_no


def _minimal_docx_bytes() -> bytes:
    doc = Document()
    doc.add_paragraph("test")
    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf.read()


def _csv_issue_ids(content: bytes) -> set[str]:
    rows = list(csv.reader(content.decode("utf-8-sig").splitlines()))
    if len(rows) <= 1:
        return set()
    return {row[0] for row in rows[1:]}


def test_auditor_list_issues_excludes_foreign_fund(db):
    _, _, _, _, issue_ok, issue_no = _seed_two_fund_reports(db)
    with _restricted_client(db, ["100001"]) as c:
        res = c.get("/api/issues")
    app.dependency_overrides.clear()
    assert res.status_code == 200
    ids = {item["id"] for item in res.json()["items"]}
    assert str(issue_ok.id) in ids
    assert str(issue_no.id) not in ids


def test_auditor_list_issues_foreign_report_id_403(db):
    _, _, _, r_no, _, _ = _seed_two_fund_reports(db)
    with _restricted_client(db, ["100001"]) as c:
        res = c.get(f"/api/issues?report_id={r_no.id}")
    app.dependency_overrides.clear()
    assert res.status_code == 403


def test_auditor_cannot_upload_foreign_fund(db):
    fund_no = Fund(id=uuid.uuid4(), code="100002", name="不可见")
    db.add(fund_no)
    db.commit()
    with _restricted_client(db, ["100001"]) as c:
        res = c.post(
            "/api/reports/upload",
            data={
                "fund_code": "100002",
                "report_type": "年报",
                "period_end": "2025-12-31",
            },
            files={"file": ("test.docx", _minimal_docx_bytes(), "application/octet-stream")},
        )
    app.dependency_overrides.clear()
    assert res.status_code == 403


def test_current_auditing_skips_foreign_fund_report(db):
    fund_ok = Fund(id=uuid.uuid4(), code="100001", name="可见")
    fund_no = Fund(id=uuid.uuid4(), code="100002", name="不可见")
    db.add_all([fund_ok, fund_no])
    db.flush()
    r_ok = Report(
        id=uuid.uuid4(),
        fund_id=fund_ok.id,
        report_type="年报",
        period_end=date(2025, 12, 31),
        status="待复核",
    )
    r_no = Report(
        id=uuid.uuid4(),
        fund_id=fund_no.id,
        report_type="年报",
        period_end=date(2025, 12, 31),
        status="待复核",
    )
    db.add_all([r_ok, r_no])
    db.commit()
    with _restricted_client(db, ["100001"]) as c:
        res = c.get("/api/reports/current-auditing")
    app.dependency_overrides.clear()
    assert res.status_code == 200
    assert res.json()["report_id"] == str(r_ok.id)


def test_robot_chat_foreign_report_id_403(db):
    _, _, _, r_no, _, _ = _seed_two_fund_reports(db)
    with _restricted_client(db, ["100001"]) as c:
        res = c.post(
            "/api/robot/chat",
            json={"report_id": str(r_no.id), "message": "hello"},
        )
    app.dependency_overrides.clear()
    assert res.status_code == 403


def test_auditor_export_excludes_foreign_fund(db):
    _, _, _, _, issue_ok, issue_no = _seed_two_fund_reports(db)
    with _restricted_client(db, ["100001"]) as c:
        res = c.get("/api/issues/export")
    app.dependency_overrides.clear()
    assert res.status_code == 200
    ids = _csv_issue_ids(res.content)
    assert str(issue_ok.id) in ids
    assert str(issue_no.id) not in ids


def test_auditor_export_foreign_report_id_403(db):
    _, _, _, r_no, _, _ = _seed_two_fund_reports(db)
    with _restricted_client(db, ["100001"]) as c:
        res = c.get(f"/api/issues/export?report_id={r_no.id}")
    app.dependency_overrides.clear()
    assert res.status_code == 403


def test_auditor_batch_export_strips_foreign_ids(db):
    _, _, _, _, issue_ok, issue_no = _seed_two_fund_reports(db)
    with _restricted_client(db, ["100001"]) as c:
        res = c.post(
            "/api/issues/batch-export",
            json={"ids": [str(issue_ok.id), str(issue_no.id)]},
        )
    app.dependency_overrides.clear()
    assert res.status_code == 200
    ids = _csv_issue_ids(res.content)
    assert ids == {str(issue_ok.id)}


def test_auditor_batch_export_foreign_ids_only_empty(db):
    _, _, _, _, _, issue_no = _seed_two_fund_reports(db)
    with _restricted_client(db, ["100001"]) as c:
        res = c.post(
            "/api/issues/batch-export",
            json={"ids": [str(issue_no.id)]},
        )
    app.dependency_overrides.clear()
    assert res.status_code == 200
    assert _csv_issue_ids(res.content) == set()
