"""报告接口测试"""

import uuid
from datetime import date, datetime, timedelta, timezone

from app.models.models import AuditSession, Fund, Report
from tests.conftest import seed_fund, seed_report, seed_issue, seed_user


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

    def test_filter_by_multiple_statuses(self, client, db):
        """逗号分隔多状态：待提取+待审核+审核中合计"""
        fund = seed_fund(db)
        seed_report(db, fund, status="待提取")
        seed_report(db, fund, status="待审核")
        seed_report(db, fund, status="审核中")
        seed_report(db, fund, status="待复核")
        seed_report(db, fund, status="已完成")

        resp = client.get(
            "/api/reports",
            params={"status": "待提取,待审核,审核中", "page": 1, "page_size": 1},
        )
        data = resp.json()
        assert data["total"] == 3
        assert len(data["items"]) == 1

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


def _make_fund(db, code: str, fund_type: str) -> Fund:
    fund = Fund(id=uuid.uuid4(), code=code, name=f"基金{code}", type=fund_type)
    db.add(fund)
    db.commit()
    db.refresh(fund)
    return fund


def _make_report(db, fund, report_type: str, period_end: date, status: str = "待审核") -> Report:
    report = Report(
        id=uuid.uuid4(),
        fund_id=fund.id,
        report_type=report_type,
        period_end=period_end,
        status=status,
    )
    db.add(report)
    db.commit()
    db.refresh(report)
    return report


class TestListReportsFilters:
    """报告列表新增筛选参数：report_type / fund_type / issue_level / period"""

    def test_filter_by_report_type_group(self, client, db):
        """quarterly 分组匹配 q1-q4 及中文标签「季报」"""
        fund = seed_fund(db)
        _make_report(db, fund, "q1", date(2026, 3, 31))
        _make_report(db, fund, "q3", date(2026, 9, 30))
        _make_report(db, fund, "季报", date(2026, 6, 30))  # 种子数据中文标签兼容
        _make_report(db, fund, "annual", date(2025, 12, 31))
        _make_report(db, fund, "semi", date(2025, 6, 30))

        data = client.get("/api/reports", params={"report_type": "quarterly"}).json()
        assert data["total"] == 3
        data = client.get("/api/reports", params={"report_type": "annual"}).json()
        assert data["total"] == 1
        data = client.get("/api/reports", params={"report_type": "semi"}).json()
        assert data["total"] == 1

    def test_filter_by_fund_type(self, client, db):
        """按基金类型过滤"""
        f1 = _make_fund(db, "000001", "货币型")
        f2 = _make_fund(db, "000002", "债券型")
        _make_report(db, f1, "annual", date(2025, 12, 31))
        _make_report(db, f2, "annual", date(2025, 12, 31))

        data = client.get("/api/reports", params={"fund_type": "货币型"}).json()
        assert data["total"] == 1
        assert data["items"][0]["fund"]["code"] == "000001"

    def test_filter_by_issue_level(self, client, db):
        """按报告最高问题严重度过滤"""
        fund = seed_fund(db)
        r_danger = _make_report(db, fund, "annual", date(2025, 12, 31))
        seed_issue(db, r_danger, severity="danger")
        seed_issue(db, r_danger, severity="warning")  # 最高仍为 danger
        r_warning = _make_report(db, fund, "annual", date(2025, 12, 31))
        seed_issue(db, r_warning, severity="warning")
        r_info = _make_report(db, fund, "annual", date(2025, 12, 31))
        seed_issue(db, r_info, severity="info")
        _make_report(db, fund, "annual", date(2025, 12, 31))  # 无问题

        data = client.get("/api/reports", params={"issue_level": "danger"}).json()
        assert data["total"] == 1 and data["items"][0]["id"] == str(r_danger.id)
        data = client.get("/api/reports", params={"issue_level": "warning"}).json()
        assert data["total"] == 1 and data["items"][0]["id"] == str(r_warning.id)
        data = client.get("/api/reports", params={"issue_level": "info"}).json()
        assert data["total"] == 1 and data["items"][0]["id"] == str(r_info.id)
        data = client.get("/api/reports", params={"issue_level": "none"}).json()
        assert data["total"] == 1

    def test_filter_by_period(self, client, db):
        """按报告期过滤：年份（YYYY）匹配该年全部报告，精确日期兼容保留"""
        fund = seed_fund(db)
        _make_report(db, fund, "q1", date(2026, 3, 31))
        _make_report(db, fund, "semi", date(2026, 6, 30))
        _make_report(db, fund, "annual", date(2025, 12, 31))

        # 年份筛选：2026 年应命中 q1 + semi 两份
        data = client.get("/api/reports", params={"period": "2026"}).json()
        assert data["total"] == 2
        data = client.get("/api/reports", params={"period": "2025"}).json()
        assert data["total"] == 1
        # 精确日期格式兼容
        data = client.get("/api/reports", params={"period": "2026-03-31"}).json()
        assert data["total"] == 1
        assert data["items"][0]["report_type"] == "q1"
        # 非法格式不报错，退化为未筛选
        data = client.get("/api/reports", params={"period": "not-a-date"}).json()
        assert data["total"] == 3

    def test_period_years_endpoint(self, client, db):
        """年份选项端点：倒序去重，随数据增加自动扩展"""
        resp = client.get("/api/reports/period-years")
        assert resp.status_code == 200
        assert resp.json()["years"] == []

        fund = seed_fund(db)
        _make_report(db, fund, "q1", date(2026, 3, 31))
        _make_report(db, fund, "semi", date(2026, 6, 30))
        data = client.get("/api/reports/period-years").json()
        assert data["years"] == [2026]

        # 新增更早年份数据后选项自动扩展
        _make_report(db, fund, "annual", date(2023, 12, 31))
        data = client.get("/api/reports/period-years").json()
        assert data["years"] == [2026, 2023]

    def test_filters_combined(self, client, db):
        """组合筛选：类型 + 基金类型 + 报告期"""
        f1 = _make_fund(db, "000001", "货币型")
        f2 = _make_fund(db, "000002", "债券型")
        _make_report(db, f1, "q1", date(2026, 3, 31))
        _make_report(db, f1, "annual", date(2025, 12, 31))
        _make_report(db, f2, "q1", date(2026, 3, 31))

        data = client.get(
            "/api/reports",
            params={"report_type": "quarterly", "fund_type": "货币型", "period": "2026-03-31"},
        ).json()
        assert data["total"] == 1
        assert data["items"][0]["fund"]["code"] == "000001"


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

    def test_get_report_audit_verdict_returns_latest_session(self, client, db):
        """GET /reports/{id} 返回最近一次的 robot_verdict"""
        user = seed_user(db, username="verdict_tester")
        fund = seed_fund(db)
        report = seed_report(db, fund, status="待复核")
        old = AuditSession(
            id=uuid.uuid4(),
            report_id=report.id,
            operator=user.id,
            robot_verdict="旧",
            started_at=datetime.now(timezone.utc) - timedelta(hours=2),
        )
        new = AuditSession(
            id=uuid.uuid4(),
            report_id=report.id,
            operator=user.id,
            robot_verdict="新",
            started_at=datetime.now(timezone.utc) - timedelta(hours=1),
        )
        db.add_all([old, new])
        db.commit()

        resp = client.get(f"/api/reports/{report.id}")
        assert resp.status_code == 200
        assert resp.json()["audit_verdict"] == "新"

    def test_get_nonexistent(self, client):
        """不存在的报告返回 404"""
        import uuid
        resp = client.get(f"/api/reports/{uuid.uuid4()}")
        assert resp.status_code == 404
