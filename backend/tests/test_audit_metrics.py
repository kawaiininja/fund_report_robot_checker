"""近 N 个工作日审核质量指标计算测试"""

from datetime import datetime

from app.services.audit_metrics import compute_recent_audit_quality, recent_workday_window
from tests.conftest import seed_audit_session, seed_fund, seed_issue, seed_report, seed_user


class TestRecentWorkdayWindow:
    def test_wednesday_includes_today(self):
        # 2026-07-22 周三 → 窗口 {周一、周二、周三}
        start, end, days = recent_workday_window(datetime(2026, 7, 22, 15, 0), 3)
        assert [d.isoformat() for d in days] == ["2026-07-20", "2026-07-21", "2026-07-22"]
        assert start == datetime(2026, 7, 20, 0, 0)
        assert end == datetime(2026, 7, 22, 15, 0)

    def test_monday_spans_weekend(self):
        # 2026-07-20 周一 → {上周四、上周五、周一}
        _, _, days = recent_workday_window(datetime(2026, 7, 20, 9, 0), 3)
        assert [d.isoformat() for d in days] == ["2026-07-16", "2026-07-17", "2026-07-20"]

    def test_weekend_today_skipped(self):
        # 2026-07-19 周日（非工作日）→ {上周三、四、五}
        _, _, days = recent_workday_window(datetime(2026, 7, 19, 12, 0), 3)
        assert [d.isoformat() for d in days] == ["2026-07-15", "2026-07-16", "2026-07-17"]


class TestComputeRecentAuditQuality:
    NOW = datetime(2026, 7, 22, 15, 0)  # 周三，窗口 07-20 ~ 07-22

    def test_empty_db(self, db):
        result = compute_recent_audit_quality(db, now=self.NOW)
        assert result["reports_audited"] == 0
        assert result["issues"] == {"total": 0, "danger": 0, "warning": 0, "info": 0, "danger_rate": 0.0}
        assert result["auto_pass_rate"] == 0.0
        assert result["human_machine_confirm_rate"] == 0.0
        assert result["danger_handled_rate"] == 0.0
        assert result["window"]["start"] == "2026-07-20"
        assert result["window"]["end"] == "2026-07-22"

    def test_metrics_with_data(self, db):
        fund = seed_fund(db)
        user = seed_user(db)
        r1 = seed_report(db, fund, status="审核完成")
        r2 = seed_report(db, fund, status="审核完成")
        r3 = seed_report(db, fund, status="审核完成")  # 窗口外完成
        r4 = seed_report(db, fund, status="审核完成")  # 零问题，拉高自动通过率

        seed_audit_session(db, r1, user, started_at=datetime(2026, 7, 21, 9), completed_at=datetime(2026, 7, 21, 10))
        seed_audit_session(db, r2, user, started_at=datetime(2026, 7, 22, 8), completed_at=datetime(2026, 7, 22, 9))
        seed_audit_session(db, r3, user, started_at=datetime(2026, 7, 15, 8), completed_at=datetime(2026, 7, 15, 9))
        seed_audit_session(db, r4, user, started_at=datetime(2026, 7, 22, 10), completed_at=datetime(2026, 7, 22, 11))

        # r1: danger 已确认 + warning 已驳回（均已处理）；r2: info 未处理；r3: 窗口外 danger
        d1 = seed_issue(db, r1, severity="danger", status="已确认")
        d1.created_at = datetime(2026, 7, 21, 11)
        d1.handled_at = datetime(2026, 7, 21, 14)
        w1 = seed_issue(db, r1, severity="warning", status="已驳回")
        w1.created_at = datetime(2026, 7, 21, 11)
        w1.handled_at = datetime(2026, 7, 21, 15)
        i1 = seed_issue(db, r2, severity="info")
        i1.created_at = datetime(2026, 7, 22, 9, 30)
        out = seed_issue(db, r3, severity="danger")
        out.created_at = datetime(2026, 7, 15, 10)
        db.add_all([d1, w1, i1, out])
        db.commit()

        result = compute_recent_audit_quality(db, now=self.NOW)

        assert result["reports_audited"] == 3  # r1, r2, r4（r3 在窗口外）
        assert result["issues"]["total"] == 3  # 窗口内：danger + warning + info
        assert result["issues"]["danger"] == 1
        assert result["issues"]["warning"] == 1
        assert result["issues"]["info"] == 1
        assert result["issues"]["danger_rate"] == round(1 / 3, 4)
        # 3 份被审报告中 2 份有问题 → 1/3 自动通过
        assert result["auto_pass_rate"] == 33.3
        # 已处理 2 条（danger 已确认 + warning 已驳回），其中 1 条已确认
        assert result["human_machine_confirm_rate"] == 50.0
        # 窗口内 1 条 danger 且已处理
        assert result["danger_handled_rate"] == 100.0
