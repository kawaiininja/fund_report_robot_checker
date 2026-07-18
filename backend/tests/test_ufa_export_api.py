"""G5: Web 端提取结果 / 核对结果导出端点测试"""

import uuid

from app.models.models import (
    UFAExtractionRun,
    UFAFieldValue,
    UFAReconciliationResult,
    UFAReconciliationRun,
)
from tests.conftest import seed_fund, seed_report


def _seed_ufa_data(db):
    fund = seed_fund(db, code="888100", name="导出测试基金")
    report = seed_report(db, fund=fund, report_type="年报")
    extract_run = UFAExtractionRun(
        id=uuid.uuid4(),
        report_id=report.id,
        fund_code=fund.code,
        report_type=report.report_type,
        period="2025",
        status="success",
    )
    db.add(extract_run)
    db.flush()
    db.add(UFAFieldValue(
        id=uuid.uuid4(),
        run_id=extract_run.id,
        report_id=report.id,
        category="资产负债表",
        ufa_address="1 资产负债表_资产总计_期末数",
        label="资产总计",
        raw_value="1,000.00",
        numeric_value=1000.0,
    ))
    recon_run = UFAReconciliationRun(
        id=uuid.uuid4(),
        extract_run_id=extract_run.id,
        report_id=report.id,
        scope="current",
        status="success",
    )
    db.add(recon_run)
    db.flush()
    db.add(UFAReconciliationResult(
        id=uuid.uuid4(),
        run_id=recon_run.id,
        rule_code="REC-001",
        rule_name="资产恒等式",
        formula="A = B",
        status="pass",
        severity="warning",
        left_value="100.00",
        right_value="100.00",
        diff_value="0.00",
        message="核对一致",
    ))
    db.commit()
    return report


class TestUfaFieldsExport:
    def test_export_csv(self, client, db):
        report = _seed_ufa_data(db)
        resp = client.get(f"/api/reports/{report.id}/ufa-fields/export", params={"format": "csv"})
        assert resp.status_code == 200, resp.text
        assert "attachment" in resp.headers["content-disposition"]
        body = resp.content.decode("utf-8-sig")
        assert "ufa_address" in body or "UFA地址" in body
        assert "1 资产负债表_资产总计_期末数" in body

    def test_export_xlsx(self, client, db):
        report = _seed_ufa_data(db)
        resp = client.get(f"/api/reports/{report.id}/ufa-fields/export", params={"format": "xlsx"})
        assert resp.status_code == 200, resp.text
        assert resp.content[:2] == b"PK"
        assert "spreadsheetml" in resp.headers["content-type"]

    def test_export_no_run_returns_404(self, client, db):
        fund = seed_fund(db, code="888101", name="无数据基金")
        report = seed_report(db, fund=fund, report_type="年报")
        db.commit()
        resp = client.get(f"/api/reports/{report.id}/ufa-fields/export")
        assert resp.status_code == 404


class TestUfaReconciliationExport:
    def test_export_csv(self, client, db):
        report = _seed_ufa_data(db)
        resp = client.get(
            f"/api/reports/{report.id}/ufa-reconciliations/export",
            params={"format": "csv", "scope": "current"},
        )
        assert resp.status_code == 200, resp.text
        body = resp.content.decode("utf-8-sig")
        assert "REC-001" in body
        assert "资产恒等式" in body

    def test_export_xlsx(self, client, db):
        report = _seed_ufa_data(db)
        resp = client.get(
            f"/api/reports/{report.id}/ufa-reconciliations/export",
            params={"format": "xlsx", "scope": "current"},
        )
        assert resp.status_code == 200, resp.text
        assert resp.content[:2] == b"PK"

    def test_export_no_run_returns_404(self, client, db):
        fund = seed_fund(db, code="888102", name="无核对基金")
        report = seed_report(db, fund=fund, report_type="年报")
        db.commit()
        resp = client.get(f"/api/reports/{report.id}/ufa-reconciliations/export")
        assert resp.status_code == 404
