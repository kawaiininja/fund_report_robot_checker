"""统计接口测试"""

from datetime import date, datetime, timedelta, timezone

from app.routers.analytics import (
    _add_workdays,
    _next_workday,
    _workdays_between,
    compute_disclosure_progress,
)
from tests.conftest import seed_audit_session, seed_fund, seed_report, seed_issue, seed_rule, seed_user


class TestDisclosureWorkdays:
    def test_next_workday_rolls_weekend(self):
        # 2026-07-04 是周六 → 顺延到 7-06 周一
        assert _next_workday(date(2026, 7, 4)) == date(2026, 7, 6)
        # 工作日不变
        assert _next_workday(date(2026, 7, 1)) == date(2026, 7, 1)

    def test_workdays_between(self):
        # 2026-07-01(三) ~ 2026-07-07(二)：7 天含 5 个工作日
        assert _workdays_between(date(2026, 7, 1), date(2026, 7, 7)) == 5
        assert _workdays_between(date(2026, 7, 4), date(2026, 7, 5)) == 0  # 纯周末
        assert _workdays_between(date(2026, 7, 7), date(2026, 7, 1)) == 0  # 倒序

    def test_add_workdays(self):
        # 从 2026-07-01(三) 起第 15 个工作日 → 2026-07-21(二)
        assert _add_workdays(date(2026, 7, 1), 15) == date(2026, 7, 21)
        assert _add_workdays(date(2026, 7, 1), 1) == date(2026, 7, 1)
        # 起始日为周末时先顺延：2026-10-03(六) 起第 1 个工作日 → 10-05(一)
        assert _add_workdays(date(2026, 10, 3), 1) == date(2026, 10, 5)

    def test_progress_in_half_year_window(self):
        # 2026-07-22(三) 在半年报窗口内：7-01 起已过 16 个工作日，16/60 = 27%
        assert compute_disclosure_progress(datetime(2026, 7, 22)) == 27

    def test_progress_window_first_and_last_day(self):
        # 窗口首日：1/60 = 2%
        assert compute_disclosure_progress(datetime(2026, 7, 1)) == 2
        # 窗口最后工作日：60/60 = 100%
        assert compute_disclosure_progress(datetime(2026, 9, 22)) == 100

    def test_progress_outside_window(self):
        # 2026-05-20 不在任何窗口（Q1 窗口 4-01 起 15 个工作日，约至 4-21）
        assert compute_disclosure_progress(datetime(2026, 5, 20)) == 0


class TestDashboard:
    def test_dashboard_empty(self, client):
        """空数据库返回零值"""
        resp = client.get("/api/analytics/dashboard")
        assert resp.status_code == 200
        data = resp.json()
        assert data["reports"]["total"] == 0
        assert data["reports"]["pending"] == 0
        assert data["pending_issues"]["total"] == 0
        assert data["deltas"]["pending_reports"] == 0
        assert data["throughput_trend"] == [0] * 12
        assert "disclosure_progress" in data

    def test_dashboard_with_data(self, client, db):
        """有数据时正确聚合"""
        fund = seed_fund(db)
        r1 = seed_report(db, fund, status="待审核")
        r2 = seed_report(db, fund, status="审核完成")
        seed_issue(db, r1, severity="danger", status="待处理")
        seed_issue(db, r1, severity="warning", status="待处理")
        seed_issue(db, r2, severity="info", status="已处理")

        resp = client.get("/api/analytics/dashboard")
        data = resp.json()
        assert data["reports"]["total"] == 2
        assert data["reports"]["pending"] == 1
        assert data["reports"]["completed"] == 1
        assert data["pending_issues"]["danger"] == 1
        assert data["pending_issues"]["warning"] == 1
        assert data["issues"]["total"] == 3

    def test_dashboard_throughput_by_session_completion(self, client, db):
        """throughput_trend 按 AuditSession.completed_at 统计"""
        fund = seed_fund(db)
        user = seed_user(db)
        report = seed_report(db, fund, status="审核完成")
        now = datetime.now()
        today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)
        seed_audit_session(
            db,
            report,
            user,
            started_at=today_start + timedelta(hours=9),
            completed_at=today_start + timedelta(hours=10),
        )

        resp = client.get("/api/analytics/dashboard")
        assert resp.status_code == 200
        assert resp.json()["throughput_trend"][-1] == 1


class TestIssueDistribution:
    def test_issue_distribution_stacked_by_source(self, client, db):
        fund = seed_fund(db)
        report = seed_report(db, fund)
        seed_issue(db, report, severity="danger", issue_source="rule")
        seed_issue(db, report, severity="warning", issue_source="data_validator")
        seed_issue(db, report, severity="info", issue_source="ai_audit")
        seed_issue(db, report, severity="warning", element_type="format")

        resp = client.get("/api/analytics/issue-distribution")
        assert resp.status_code == 200
        data = resp.json()
        types = {item["type"] for item in data["stacked_by_source"]}
        assert "数值比对" in types
        assert "文字表述" in types
        assert "格式规范" in types
        assert "跨期比对" in types
        assert sum(item["danger"] + item["warning"] + item["info"] for item in data["stacked_by_source"]) == 4

    def test_issue_distribution_exclude_closed(self, client, db):
        fund = seed_fund(db)
        report = seed_report(db, fund)
        seed_issue(db, report, severity="danger", status="待处理")
        seed_issue(db, report, severity="warning", status="已关闭")

        resp_all = client.get("/api/analytics/issue-distribution", params={"exclude_closed": False})
        resp_open = client.get("/api/analytics/issue-distribution", params={"exclude_closed": True})
        assert resp_all.status_code == 200
        assert resp_open.status_code == 200
        total_all = sum(resp_all.json()["distribution"].values())
        total_open = sum(resp_open.json()["distribution"].values())
        assert total_all == 2
        assert total_open == 1


class TestRulePerformance:
    def test_rule_performance_returns_rule_metadata(self, client, db):
        fund = seed_fund(db)
        report = seed_report(db, fund)
        rule_a = seed_rule(db, code="R-A001", name="规则A")
        rule_b = seed_rule(db, code="R-B001", name="规则B")
        seed_issue(db, report, rule_id=rule_a.id)
        seed_issue(db, report, rule_id=rule_a.id)
        seed_issue(db, report, rule_id=rule_b.id)

        resp = client.get("/api/analytics/rule-performance")
        assert resp.status_code == 200
        top_rules = resp.json()["top_rules"]
        assert len(top_rules) == 2
        assert top_rules[0]["rule_code"] == "R-A001"
        assert top_rules[0]["rule_name"] == "规则A"
        assert top_rules[0]["hits"] == 2
        assert top_rules[1]["hits"] == 1


class TestSummary:
    def test_summary_empty(self, client):
        """空数据库 danger_rate 为 0"""
        resp = client.get("/api/analytics/summary")
        assert resp.status_code == 200
        data = resp.json()
        assert data["danger_rate"] == 0.0
        assert data["total_reports"] == 0
        assert data["period_reports"] == 0
        assert data["period_danger_handled"] == 0
        assert "human_machine_confirm_rate" in data

    def test_summary_deltas(self, client, db):
        """deltas 字段存在且为数字"""
        fund = seed_fund(db)
        seed_report(db, fund, status="审核完成")

        resp = client.get("/api/analytics/summary")
        assert resp.status_code == 200
        deltas = resp.json()["deltas"]
        assert isinstance(deltas["reports_delta_pct"], (int, float))
        assert isinstance(deltas["auto_pass_delta_pp"], (int, float))
        assert isinstance(deltas["duration_delta_sec"], (int, float))
        assert isinstance(deltas["agree_delta_pp"], (int, float))

    def test_summary_with_issues(self, client, db):
        """正确计算 danger_rate"""
        fund = seed_fund(db)
        report = seed_report(db, fund, status="审核完成")
        seed_issue(db, report, severity="danger")
        seed_issue(db, report, severity="warning")
        seed_issue(db, report, severity="info")
        seed_issue(db, report, severity="info")

        resp = client.get("/api/analytics/summary")
        data = resp.json()
        # 1 danger / 4 total = 0.25
        assert data["danger_rate"] == 0.25
        assert data["total_issues"] == 4
        assert data["period_issues"] == 4

    def test_summary_with_quarter(self, client, db):
        """季度筛选时 period_* 只统计该季度内数据"""
        fund = seed_fund(db)
        report = seed_report(db, fund, status="审核完成")
        issue = seed_issue(db, report, severity="danger", status="已确认")
        issue.created_at = datetime(2026, 2, 15)
        issue.handled_at = datetime(2026, 2, 20)
        db.add(issue)
        db.commit()

        resp = client.get("/api/analytics/summary", params={"quarter": "2026Q1"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["period_reports"] >= 0
        assert data["period_danger_count"] == 1
        assert data["period_danger_handled"] == 1
        assert data["intercept_rate"] == 100.0
        assert "deltas" in data

    def test_summary_quarter_filter(self, client, db):
        """period_reports 只统计所选季度内的报告"""
        fund = seed_fund(db)
        in_q = seed_report(db, fund, status="审核完成")
        out_q = seed_report(db, fund, status="审核完成")
        in_q.created_at = datetime(2026, 1, 10)
        out_q.created_at = datetime(2026, 4, 10)
        db.add_all([in_q, out_q])
        db.commit()

        resp = client.get("/api/analytics/summary", params={"quarter": "2026Q1"})
        assert resp.status_code == 200
        assert resp.json()["period_reports"] == 1

    def test_summary_period_today_empty(self, client):
        """period=today 空库返回合法零值"""
        resp = client.get("/api/analytics/summary", params={"period": "today"})
        assert resp.status_code == 200
        data = resp.json()
        assert data["period_reports"] == 0
        assert data["period_danger_handled"] == 0
        assert "perf_rating" in data
        assert "deltas" in data

    def test_summary_period_today_counts_today_only(self, client, db):
        """period=today 只统计今日创建的报告"""
        fund = seed_fund(db)
        today_r = seed_report(db, fund, status="审核完成")
        yesterday_r = seed_report(db, fund, status="审核完成")
        now = datetime.now()
        # 时间安全：直接使用 now（必为“今日”且不晚于查询时刻）。
        # 原实现 now.replace(hour=10) 在 10:00 前运行时会把记录打到未来，
        # 若端点按 <= now 过滤则漏计，导致 00:00–10:00 窗口内 flake。
        today_r.created_at = now
        yesterday_r.created_at = now - timedelta(days=1)
        db.add_all([today_r, yesterday_r])
        db.commit()

        resp = client.get("/api/analytics/summary", params={"period": "today"})
        assert resp.status_code == 200
        assert resp.json()["period_reports"] == 1

    def test_summary_period_and_quarter_conflict(self, client):
        """period 与 quarter 同时传返回 400"""
        resp = client.get(
            "/api/analytics/summary",
            params={"period": "today", "quarter": "2026Q1"},
        )
        assert resp.status_code == 400

    def test_summary_period_invalid(self, client):
        """非法 period 返回 400"""
        resp = client.get("/api/analytics/summary", params={"period": "week"})
        assert resp.status_code == 400


class TestTrend:
    def test_trend_default(self, client):
        """趋势接口默认返回 30 天"""
        resp = client.get("/api/analytics/trend")
        assert resp.status_code == 200
        data = resp.json()
        assert data["period"] == "days"
        assert data["days"] == 30
        assert isinstance(data["data"], list)

    def test_trend_auto_pass(self, client, db):
        """auto_pass 不超过 count"""
        fund = seed_fund(db)
        clean = seed_report(db, fund, status="审核完成")
        dirty = seed_report(db, fund, status="审核完成")
        seed_issue(db, dirty, severity="warning")
        today = datetime.now().replace(hour=12, minute=0, second=0, microsecond=0)
        clean.created_at = today
        dirty.created_at = today
        db.add_all([clean, dirty])
        db.commit()

        resp = client.get("/api/analytics/trend", params={"days": 7})
        assert resp.status_code == 200
        for point in resp.json()["data"]:
            assert point["auto_pass"] <= point["count"]


class TestCostSavings:
    def test_cost_savings_fields(self, client, db):
        fund = seed_fund(db)
        seed_report(db, fund, status="审核完成")

        resp = client.get("/api/analytics/cost-savings")
        assert resp.status_code == 200
        data = resp.json()
        assert data["saved_hours"] >= 0
        assert 0 <= data["speedup_pct"] <= 100
        assert "non_danger_ratio_pct" in data
        assert data["manual_hours_per_report"] == 1.54
        assert data["hourly_rate"] == 550

    def test_cost_savings_reads_system_config(self, client, db):
        """SystemConfig 覆盖人工工时与时薪"""
        from app.models.models import SystemConfig

        fund = seed_fund(db)
        seed_report(db, fund, status="审核完成")
        db.add_all(
            [
                SystemConfig(
                    key="analytics_manual_hours_per_report",
                    value="2.0",
                    description="test",
                ),
                SystemConfig(
                    key="analytics_hourly_rate",
                    value="1000",
                    description="test",
                ),
            ]
        )
        db.commit()

        resp = client.get("/api/analytics/cost-savings")
        assert resp.status_code == 200
        data = resp.json()
        assert data["manual_hours_per_report"] == 2.0
        assert data["hourly_rate"] == 1000
        assert data["saved_hours"] == 2  # 1 report * 2.0h
        assert data["saved_amount_wan"] == 0.2  # 2h * 1000 / 10000


class TestRobotPerformance:
    def test_robot_performance_dimensions(self, client):
        resp = client.get("/api/analytics/robot-performance")
        assert resp.status_code == 200
        labels = [d["label"] for d in resp.json()["dimensions"]]
        assert labels == ["数值勾稽", "文字审核", "规则引擎", "人工标注", "通道 L"]
        for dim in resp.json()["dimensions"]:
            assert dim["value"] >= 50

    def test_robot_performance_by_issue_source(self, client, db):
        """雷达按 issue_source 聚合，不再依赖 Rule.category"""
        fund = seed_fund(db)
        report = seed_report(db, fund)
        # 全部问题落在数值勾稽 → 该维度触底 50，其余通道无问题 → 100
        for _ in range(4):
            seed_issue(db, report, issue_source="data_validator")

        resp = client.get("/api/analytics/robot-performance")
        assert resp.status_code == 200
        by_label = {d["label"]: d["value"] for d in resp.json()["dimensions"]}
        assert by_label["数值勾稽"] == 50
        assert by_label["文字审核"] == 100
        assert by_label["规则引擎"] == 100
        assert by_label["人工标注"] == 100


class TestPhase1aSourceMapping:
    """Phase 1a Task 2：新增来源映射（banned_word / huaanwork_*）。"""

    def test_banned_word_maps_to_text_expression_and_rule_engine(self, client, db):
        """banned_word 同时进入「文字表述」分类与「规则引擎」雷达。"""
        fund = seed_fund(db)
        report = seed_report(db, fund)
        seed_issue(db, report, severity="danger", issue_source="banned_word")

        resp = client.get("/api/analytics/issue-distribution")
        assert resp.status_code == 200
        stacked = {item["type"]: item for item in resp.json()["stacked_by_source"]}
        assert stacked["文字表述"]["danger"] == 1

        resp = client.get("/api/analytics/robot-performance")
        assert resp.status_code == 200
        by_label = {d["label"]: d["value"] for d in resp.json()["dimensions"]}
        assert by_label["规则引擎"] == 50

    def test_huaanwork_sources_map_to_text_expression_and_text_audit(self, client, db):
        """huaanwork_compliance/huaanwork_typo 进入「文字表述」与「文字审核」。"""
        fund = seed_fund(db)
        report = seed_report(db, fund)
        seed_issue(db, report, severity="warning", issue_source="huaanwork_compliance")
        seed_issue(db, report, severity="warning", issue_source="huaanwork_typo")

        resp = client.get("/api/analytics/issue-distribution")
        assert resp.status_code == 200
        stacked = {item["type"]: item for item in resp.json()["stacked_by_source"]}
        assert stacked["文字表述"]["warning"] == 2

        resp = client.get("/api/analytics/robot-performance")
        assert resp.status_code == 200
        by_label = {d["label"]: d["value"] for d in resp.json()["dimensions"]}
        assert by_label["文字审核"] == 50
        assert by_label["规则引擎"] == 100


class TestGrowthTimeline:
    def test_growth_timeline_empty(self, client):
        resp = client.get("/api/analytics/growth-timeline")
        assert resp.status_code == 200
        assert "events" in resp.json()
        assert isinstance(resp.json()["events"], list)


class TestValidationSummary:
    def test_validation_summary_fund_filter(self, client, db):
        fund_a = seed_fund(db, code="040008", name="基金A")
        fund_b = seed_fund(db, code="040009", name="基金B")
        report_a = seed_report(db, fund_a)
        report_b = seed_report(db, fund_b)
        seed_issue(db, report_a, severity="danger")
        seed_issue(db, report_a, severity="warning")
        seed_issue(db, report_b, severity="info")

        resp_all = client.get("/api/analytics/validation-summary")
        resp_a = client.get("/api/analytics/validation-summary", params={"fund_code": "040008"})
        assert resp_all.status_code == 200
        assert resp_a.status_code == 200
        assert resp_all.json()["total"] == 3
        assert resp_a.json()["total"] == 2
        assert resp_a.json()["by_severity"]["danger"] == 1
