import uuid
from decimal import Decimal
from app.models.models import Report, UFAExtractionRun, UFAFieldValue
from tests.conftest import seed_fund, seed_report


class TestUfaFieldsApi:
    def test_get_ufa_fields_not_found(self, client):
        """测试获取不存在的报告的UFA字段，返回404"""
        res = client.get(f"/api/reports/{uuid.uuid4()}/ufa-fields")
        assert res.status_code == 404
        assert "报告不存在" in res.json()["detail"]

    def test_get_ufa_fields_empty(self, client, db):
        """测试没有UFA提取记录时，返回空列表"""
        fund = seed_fund(db, code="999001", name="测试基金")
        report = seed_report(db, fund=fund, report_type="季报")
        db.commit()

        res = client.get(f"/api/reports/{report.id}/ufa-fields")
        assert res.status_code == 200
        data = res.json()
        assert data["report_id"] == str(report.id)
        assert data["run_id"] is None
        assert len(data["fields"]) == 0

    def test_get_ufa_fields_success(self, client, db):
        """测试成功获取UFA提取字段"""
        fund = seed_fund(db, code="999002", name="测试基金2")
        report = seed_report(db, fund=fund, report_type="季报")
        db.commit()

        # 创建 UFAExtractionRun
        run = UFAExtractionRun(
            id=uuid.uuid4(),
            report_id=report.id,
            fund_code=fund.code,
            report_type=report.report_type,
            period="2026Q1",
            source_file="test.docx",
            status="success",
        )
        db.add(run)
        db.flush()

        # 创建 UFAFieldValue
        val1 = UFAFieldValue(
            id=uuid.uuid4(),
            run_id=run.id,
            report_id=report.id,
            category="概况",
            ufa_address="addr1",
            label="标签1",
            raw_value="12.34",
            numeric_value=Decimal("12.34"),
        )
        val2 = UFAFieldValue(
            id=uuid.uuid4(),
            run_id=run.id,
            report_id=report.id,
            category="概况",
            ufa_address="addr2",
            label="标签2",
            raw_value="56.78",
            numeric_value=Decimal("56.78"),
        )
        db.add_all([val1, val2])
        db.commit()

        res = client.get(f"/api/reports/{report.id}/ufa-fields")
        assert res.status_code == 200
        data = res.json()
        assert data["report_id"] == str(report.id)
        assert data["run_id"] == str(run.id)
        assert len(data["fields"]) == 2
        
        fields = data["fields"]
        assert fields[0]["category"] == "概况"
        assert fields[0]["ufa_address"] == "addr1"
        assert fields[0]["label"] == "标签1"
        assert fields[0]["raw_value"] == "12.34"
        assert fields[0]["numeric_value"] == 12.34

        assert fields[1]["category"] == "概况"
        assert fields[1]["ufa_address"] == "addr2"
        assert fields[1]["label"] == "标签2"
        assert fields[1]["raw_value"] == "56.78"
        assert fields[1]["numeric_value"] == 56.78
