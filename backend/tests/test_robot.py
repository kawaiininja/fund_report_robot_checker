"""审文接口测试"""

from tests.conftest import seed_fund, seed_report, seed_issue


class TestRobotDiary:
    def test_diary_empty(self, client):
        """无审核记录时返回默认条目"""
        resp = client.get("/api/robot/diary")
        assert resp.status_code == 200
        data = resp.json()
        assert "entries" in data
        assert len(data["entries"]) >= 1
        # 默认条目
        assert "待命" in data["entries"][0]["content"] or "暂无" in data["entries"][0]["content"]

    def test_diary_with_completed_report(self, client, db):
        """有审核完成的报告时生成日记"""
        fund = seed_fund(db, name="华安策略优选混合")
        report = seed_report(db, fund, status="审核完成", report_type="季报")
        seed_issue(db, report, severity="danger", title="严重问题")
        seed_issue(db, report, severity="warning", title="警告问题")

        resp = client.get("/api/robot/diary")
        data = resp.json()
        entries = data["entries"]
        assert len(entries) >= 1
        # 应包含基金名称
        assert "华安策略优选混合" in entries[0]["content"]
        # 应包含问题数
        assert "2 条问题" in entries[0]["content"]
        # thinking 字段存在
        assert entries[0]["thinking"]

    def test_diary_auto_pass(self, client, db):
        """无问题的报告显示自动通过"""
        fund = seed_fund(db, name="南方稳健债券")
        seed_report(db, fund, status="审核完成", report_type="季报")

        resp = client.get("/api/robot/diary")
        data = resp.json()
        entries = data["entries"]
        assert len(entries) >= 1
        assert "自动通过" in entries[0]["content"]
