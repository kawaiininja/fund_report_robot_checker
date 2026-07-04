"""统一规则治理阶段三 步骤 3.3：UFARulesManager 改造（DB 优先）测试。

验证目标：
1. RULE_SOURCE=db 时从 DB 加载勾稽规则
2. RULE_SOURCE=excel 时从 Excel 加载（保持现有逻辑）
3. RULE_SOURCE=legacy 时仅加载内置规则
4. DB 加载失败时 fallback 到内置规则（R9 预防）
5. reload 失败时保留旧快照（§6.3.3 降级路径）
6. status() 返回 rules_source 字段
"""
import uuid
from unittest.mock import patch

import pytest

from app.models.models import UnifiedRule, ReconciliationRule as ReconRuleModel
from app.services.ufa.rules_manager import UFARulesManager, get_ufa_rules_manager
from app.services.ufa.extraction_fields import builtin_reconciliation_rules
from tests.helpers_ufa import make_ufa_reconciliation_rules


def _seed_active_recon_rule(db, code="DB-RECON-001", formula="[A] == [B]", rule_sheet="当期勾稽"):
    """在 DB 中创建一条 active 勾稽规则。"""
    rule = UnifiedRule(
        id=uuid.uuid4(),
        rule_kind="reconciliation",
        code=code,
        name=f"DB勾稽_{code}",
        status="active",
        enabled=True,
        source="excel_import",
        engine_type="ufa_ast",
        engine_ref=formula,
        severity="warning",
    )
    db.add(rule)
    db.flush()

    sub = ReconRuleModel(
        rule_id=rule.id,
        recon_scope="current" if rule_sheet == "当期勾稽" else "cross",
        formula=formula,
        raw_formula=formula,
        rule_sheet=rule_sheet,
        rule_no=code,
    )
    db.add(sub)
    db.commit()
    return rule


class TestRuleSourceDb:
    """RULE_SOURCE=db 从 DB 加载。"""

    def test_load_from_db(self, db, monkeypatch):
        """DB 有 active 规则时加载到快照。"""
        from app.core.config import settings
        monkeypatch.setattr(settings, "RULE_SOURCE", "db")

        _seed_active_recon_rule(db, code="DB-LD-001", formula="[资产总计] == [负债合计] + [所有者权益合计]")

        manager = UFARulesManager()
        # mock SessionLocal 返回测试 db
        with patch("app.core.database.SessionLocal") as mock_session:
            mock_session.return_value = db
            snapshot = manager.load_at_startup(None)

        current_rules = snapshot.get_reconciliation_rules("current")
        # 内置 + DB 规则
        assert len(current_rules) > len(builtin_reconciliation_rules())
        # DB 规则应在列表中
        formulas = [r.formula for r in current_rules]
        assert "[资产总计] == [负债合计] + [所有者权益合计]" in formulas

    def test_db_empty_uses_builtin(self, db, monkeypatch):
        """DB 无 active 规则时仅使用内置规则。"""
        from app.core.config import settings
        monkeypatch.setattr(settings, "RULE_SOURCE", "db")

        manager = UFARulesManager()
        with patch("app.core.database.SessionLocal") as mock_session:
            mock_session.return_value = db
            snapshot = manager.load_at_startup(None)

        current_rules = snapshot.get_reconciliation_rules("current")
        assert len(current_rules) == len(builtin_reconciliation_rules())
        assert any("DB 中无 active" in w for w in snapshot.load_warnings)

    def test_status_returns_rules_source(self, db, monkeypatch):
        """status() 返回 rules_source 字段。"""
        from app.core.config import settings
        monkeypatch.setattr(settings, "RULE_SOURCE", "db")

        manager = UFARulesManager()
        with patch("app.core.database.SessionLocal") as mock_session:
            mock_session.return_value = db
            manager.load_at_startup(None)

        status = manager.status()
        assert status["rules_source"] == "db"


class TestRuleSourceLegacy:
    """RULE_SOURCE=legacy 仅加载内置规则。"""

    def test_load_legacy(self, db, monkeypatch):
        from app.core.config import settings
        monkeypatch.setattr(settings, "RULE_SOURCE", "legacy")

        # DB 有规则但 legacy 模式不读 DB
        _seed_active_recon_rule(db, code="LEGACY-SKIP-001")

        manager = UFARulesManager()
        snapshot = manager.load_at_startup(None)

        current_rules = snapshot.get_reconciliation_rules("current")
        assert len(current_rules) == len(builtin_reconciliation_rules())
        # DB 规则不在列表中
        formulas = [r.formula for r in current_rules]
        assert all("LEGACY-SKIP" not in r.rule_no for r in current_rules)

        assert any("legacy" in w.lower() for w in snapshot.load_warnings)


class TestFallbackOnDbFailure:
    """DB 加载失败时 fallback 到内置规则（R9 预防）。"""

    def test_db_failure_fallback_to_builtin(self, monkeypatch):
        from app.core.config import settings
        monkeypatch.setattr(settings, "RULE_SOURCE", "db")

        manager = UFARulesManager()
        # mock SessionLocal 抛异常
        with patch("app.core.database.SessionLocal") as mock_session:
            mock_session.side_effect = Exception("DB 连接失败")
            snapshot = manager.load_at_startup(None)

        # fallback 到内置规则
        current_rules = snapshot.get_reconciliation_rules("current")
        assert len(current_rules) == len(builtin_reconciliation_rules())
        assert any("fallback" in w.lower() for w in snapshot.load_warnings)


class TestReloadPreservesSnapshot:
    """reload 失败时保留旧快照（§6.3.3 降级路径）。"""

    def test_reload_failure_keeps_old_snapshot(self, db, monkeypatch):
        from app.core.config import settings
        monkeypatch.setattr(settings, "RULE_SOURCE", "db")

        manager = UFARulesManager()
        # 第一次加载成功
        with patch("app.core.database.SessionLocal") as mock_session:
            mock_session.return_value = db
            manager.load_at_startup(None)
            old_snapshot = manager.snapshot

            # 第二次 reload 失败
            mock_session.side_effect = Exception("reload 时 DB 连接失败")
            manager.reload()

        # 旧快照保留
        assert manager.snapshot is old_snapshot
        assert any("保留旧快照" in w for w in manager.snapshot.load_warnings)


class TestRuleSourceExcel:
    """RULE_SOURCE=excel 保持现有 Excel 加载逻辑。"""

    def test_excel_source_no_rules_dir(self, monkeypatch):
        from app.core.config import settings
        monkeypatch.setattr(settings, "RULE_SOURCE", "excel")

        manager = UFARulesManager()
        snapshot = manager.load_at_startup(None)

        # 无 rules_dir 时仅内置规则
        current_rules = snapshot.get_reconciliation_rules("current")
        assert len(current_rules) == len(builtin_reconciliation_rules())
        assert snapshot.rules_dir is None
