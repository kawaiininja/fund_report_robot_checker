"""问题接口测试"""

from tests.conftest import seed_fund, seed_report, seed_issue


class TestListIssues:
    def test_list_empty(self, client):
        """空列表返回正确结构"""
        resp = client.get("/api/issues")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] == 0
        assert data["items"] == []

    def test_list_with_data(self, client, db):
        """返回问题列表"""
        fund = seed_fund(db)
        report = seed_report(db, fund, status="审核完成")
        seed_issue(db, report, severity="danger", title="严重问题1")
        seed_issue(db, report, severity="warning", title="警告问题1")

        resp = client.get("/api/issues")
        data = resp.json()
        assert data["total"] == 2
        assert len(data["items"]) == 2

    def test_filter_by_severity(self, client, db):
        """按 severity 过滤"""
        fund = seed_fund(db)
        report = seed_report(db, fund, status="审核完成")
        seed_issue(db, report, severity="danger", title="严重")
        seed_issue(db, report, severity="warning", title="警告")

        resp = client.get("/api/issues", params={"severity": "danger"})
        data = resp.json()
        assert data["total"] == 1
        assert data["items"][0]["title"] == "严重"

    def test_filter_by_status(self, client, db):
        """按 status 过滤"""
        fund = seed_fund(db)
        report = seed_report(db, fund, status="审核完成")
        seed_issue(db, report, severity="danger", status="待处理", title="待处理的")
        seed_issue(db, report, severity="warning", status="已处理", title="已处理的")

        resp = client.get("/api/issues", params={"status": "待处理"})
        data = resp.json()
        assert data["total"] == 1
        assert data["items"][0]["title"] == "待处理的"


class TestUpdateIssueStatus:
    def test_update_status(self, client, db):
        """更新问题状态"""
        fund = seed_fund(db)
        report = seed_report(db, fund)
        issue = seed_issue(db, report, status="待处理")

        resp = client.patch(f"/api/issues/{issue.id}/status", json={"status": "已确认"})
        assert resp.status_code == 200

    def test_update_nonexistent(self, client):
        """更新不存在的问题返回 404"""
        import uuid
        fake_id = str(uuid.uuid4())
        resp = client.patch(f"/api/issues/{fake_id}/status", json={"status": "已确认"})
        assert resp.status_code == 404
