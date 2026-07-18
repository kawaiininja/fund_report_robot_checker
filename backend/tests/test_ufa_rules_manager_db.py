"""UFARulesManager DB-only 加载测试（独立业务表）。"""
from unittest.mock import patch

from app.models.models import ReconCurrentRule, ReconCrossRule, ReconAuditReportRule
from app.services.ufa.rules_manager import UFARulesManager


class _SessionProxy:
    """代理测试 Session，忽略 close() 以免 teardown 失败。"""

    def __init__(self, db):
        self._db = db

    def __getattr__(self, name):
        return getattr(self._db, name)

    def close(self):
        return None


def _seed_current(db, rule_no="DB-LD-001", formula="[A] == [B]"):
    db.add(ReconCurrentRule(rule_no=rule_no, formula=formula))
    db.commit()


class TestLoadFromStandaloneTables:
    def test_load_current_and_cross(self, db):
        _seed_current(db, formula="[资产总计] == [负债合计] + [所有者权益合计]")
        db.add(ReconCrossRule(rule_no="X-1", formula="[期初] == [期末]"))
        db.add(ReconAuditReportRule(rule_no="A-1", formula="[审计] == [报表]"))
        db.commit()

        manager = UFARulesManager()
        with patch("app.core.database.SessionLocal", return_value=_SessionProxy(db)):
            snapshot = manager.load_at_startup()

        formulas = [r.formula for r in snapshot.get_reconciliation_rules("current")]
        assert "[资产总计] == [负债合计] + [所有者权益合计]" in formulas
        assert len(snapshot.reconciliation_by_scope.get("跨期勾稽", [])) >= 1
        assert len(snapshot.reconciliation_by_scope.get("审计报告勾稽", [])) >= 1

        status = manager.status_dict(snapshot)
        assert status["reconciliation_audit_report"] >= 1
        assert "reconciliation_accounting" in status

    def test_empty_db_still_loads(self, db):
        manager = UFARulesManager()
        with patch("app.core.database.SessionLocal", return_value=_SessionProxy(db)):
            snapshot = manager.load_at_startup()
        assert snapshot is not None
        assert len(snapshot.get_reconciliation_rules("current")) >= 0
