"""公式编辑器 API 测试（路线 A）。"""
import uuid
from datetime import date
from decimal import Decimal

from app.models.models import Fund, Report, UFAExtractionRun, UFAFieldValue


def _seed_report_with_fields(db):
    fund = Fund(code="010001", name="测试基金", type="股票型")
    db.add(fund)
    db.flush()
    report = Report(
        fund_id=fund.id, report_type="annual", period_end=date(2024, 12, 31),
        version="初稿", file_url="/uploads/t.docx", status="待审核",
    )
    db.add(report)
    db.flush()
    run = UFAExtractionRun(
        report_id=report.id, fund_code=fund.code,
        report_type="年报", period="2024", source_file="t.docx", status="success",
    )
    db.add(run)
    db.flush()
    for addr, val in (("资产总计_本期", "100.00"), ("负债合计_本期", "40.00"), ("所有者权益_本期", "60.00")):
        db.add(UFAFieldValue(
            run_id=run.id, report_id=report.id, category="财务数据",
            ufa_address=addr, label=addr, raw_value=val, numeric_value=Decimal(val),
        ))
    db.commit()
    return report


class TestBatchValidate:
    def test_mixed_results(self, client):
        resp = client.post("/api/formula-editor/batch-validate", json={
            "items": [
                {"rule_no": "G-1", "sheet": "当期勾稽", "formula": "资产总计_本期 = 负债合计_本期 + 所有者权益_本期"},
                {"rule_no": "G-2", "sheet": "当期勾稽", "formula": "资产总计_本期 = "},
            ]
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 2 and body["invalid_count"] == 1
        assert body["results"][0]["valid"] is True
        assert body["results"][1]["valid"] is False and body["results"][1]["error"]

    def test_empty_items(self, client):
        resp = client.post("/api/formula-editor/batch-validate", json={"items": []})
        assert resp.status_code == 200 and resp.json()["total"] == 0

    def test_batch_validate_bracketed_field_refs(self, client):
        resp = client.post("/api/formula-editor/batch-validate", json={
            "items": [
                {"rule_no": "G-1", "sheet": "当期勾稽", "formula": "[资产总计_本期] = [负债合计_本期] + [所有者权益_本期]"},
            ]
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["invalid_count"] == 0
        assert body["results"][0]["valid"] is True


class TestDryRun:
    def test_dry_run_match(self, client, db):
        report = _seed_report_with_fields(db)
        resp = client.post("/api/formula-editor/dry-run", json={
            "report_id": str(report.id),
            "formula": "资产总计_本期 = 负债合计_本期 + 所有者权益_本期",
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "pass"
        assert float(body["left_value"]) == 100.0
        assert float(body["right_value"]) == 100.0

    def test_dry_run_mismatch(self, client, db):
        report = _seed_report_with_fields(db)
        resp = client.post("/api/formula-editor/dry-run", json={
            "report_id": str(report.id),
            "formula": "资产总计_本期 = 负债合计_本期",
        })
        assert resp.status_code == 200 and resp.json()["status"] == "failed"

    def test_dry_run_report_not_found(self, client, db):
        resp = client.post("/api/formula-editor/dry-run", json={
            "report_id": str(uuid.uuid4()), "formula": "A = B",
        })
        assert resp.status_code == 404

    def test_dry_run_no_extract_run_409(self, client, db):
        fund = Fund(code="010002", name="无运行基金", type="股票型")
        db.add(fund)
        db.flush()
        report = Report(
            fund_id=fund.id, report_type="annual", period_end=date(2024, 12, 31),
            version="初稿", file_url="/uploads/x.docx", status="待审核",
        )
        db.add(report)
        db.commit()
        resp = client.post("/api/formula-editor/dry-run", json={
            "report_id": str(report.id), "formula": "A = B",
        })
        assert resp.status_code == 409

    def test_dry_run_parse_error_returns_status(self, client, db):
        report = _seed_report_with_fields(db)
        resp = client.post("/api/formula-editor/dry-run", json={
            "report_id": str(report.id), "formula": "资产总计_本期 = ",
        })
        assert resp.status_code == 200
        assert resp.json()["status"] == "formula_parse_failed"

    def test_dry_run_bracketed_field_refs(self, client, db):
        """公式编辑器插入的 [字段] 引用应等价于裸字段名试算。"""
        report = _seed_report_with_fields(db)
        resp = client.post("/api/formula-editor/dry-run", json={
            "report_id": str(report.id),
            "formula": "[资产总计_本期] = [负债合计_本期] + [所有者权益_本期]",
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "pass"
        assert float(body["left_value"]) == 100.0
        assert float(body["right_value"]) == 100.0


class TestReconRulesValidateBracketed:
    def test_validate_bracketed_field_refs(self, client):
        resp = client.post("/api/recon-rules/validate", json={
            "formula": "[资产总计_本期] = [负债合计_本期] + [所有者权益_本期]",
        })
        assert resp.status_code == 200
        assert resp.json()["valid"] is True
