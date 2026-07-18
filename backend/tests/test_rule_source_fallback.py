"""UFARulesManager DB-only 路径测试（Excel/legacy RULE_SOURCE 已移除）。"""
from unittest.mock import MagicMock, patch

from app.models.models import ReconCurrentRule
from app.services.ufa.rules_manager import UFARulesManager


class _SessionProxy:
    def __init__(self, db):
        self._db = db

    def __getattr__(self, name):
        return getattr(self._db, name)

    def close(self):
        return None


class TestDbOnlyLoad:
    def test_load_from_standalone_tables(self, db):
        db.add(ReconCurrentRule(rule_no="1", formula="[A] == [B]"))
        db.commit()
        manager = UFARulesManager()
        with patch("app.core.database.SessionLocal", return_value=_SessionProxy(db)):
            snapshot = manager.load_at_startup()
        formulas = [r.formula for r in snapshot.get_reconciliation_rules("current")]
        assert "[A] == [B]" in formulas

    def test_empty_db_uses_builtin_only(self, db):
        manager = UFARulesManager()
        with patch("app.core.database.SessionLocal", return_value=_SessionProxy(db)):
            snapshot = manager.load_at_startup()
        # 无独立表数据时仍可加载（内置规则可为空列表）
        assert snapshot is not None
        assert snapshot.load_warnings is not None

    def test_db_failure_soft_fails(self):
        manager = UFARulesManager()
        mock_session = MagicMock()
        mock_session.query.side_effect = RuntimeError("db down")
        with patch("app.core.database.SessionLocal", return_value=mock_session):
            snapshot = manager.load_at_startup(fail_fast=False)
        assert snapshot is not None
        assert any("DB 加载失败" in w for w in snapshot.load_warnings)
