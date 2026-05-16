"""报告接口测试"""

from tests.conftest import seed_fund, seed_report


class TestListReports:
    def test_list_empty(self, client):
        """空列表返回正确结构"""
        resp = client.get("/api/reports")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 0
        assert data["items"] == []

    def test_list_with_data(self, client, db):
        """返回报告列表"""
        fund = seed_fund(db)
        seed_report(db, fund, status="待审核", report_type="季报")
        seed_report(db, fund, status="审核完成", report_type="年报")

        resp = client.get("/api/reports")
        data = resp.json()
        assert data["total"] == 2
        assert len(data["items"]) == 2

    def test_filter_by_status(self, client, db):
        """按状态过滤"""
        fund = seed_fund(db)
        seed_report(db, fund, status="待审核")
        seed_report(db, fund, status="审核完成")

        resp = client.get("/api/reports", params={"status": "待审核"})
        data = resp.json()
        assert data["total"] == 1

    def test_pagination(self, client, db):
        """分页参数生效"""
        fund = seed_fund(db)
        for _ in range(5):
            seed_report(db, fund, status="待审核")

        resp = client.get("/api/reports", params={"page": 1, "page_size": 2})
        data = resp.json()
        assert data["total"] == 5
        assert len(data["items"]) == 2
        assert data["page"] == 1
        assert data["page_size"] == 2


class TestReportDetail:
    def test_get_report(self, client, db):
        """获取报告详情"""
        fund = seed_fund(db)
        report = seed_report(db, fund, status="待审核")

        resp = client.get(f"/api/reports/{report.id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["id"] == str(report.id)
        assert data["report_type"] == "季报"

    def test_get_nonexistent(self, client):
        """不存在的报告返回 404"""
        import uuid
        resp = client.get(f"/api/reports/{uuid.uuid4()}")
        assert resp.status_code == 404
