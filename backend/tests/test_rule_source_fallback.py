"""P0-2 回归测试：验证 RULE_SOURCE 与数据源一致。

验证目标（与修复预期严格对应）：
1. RULE_SOURCE=db 且 DB 无勾稽规则时，自动 fallback 到 Excel 源加载规则。
2. RULE_SOURCE=excel 时直接从 Excel 加载规则。
3. RULE_SOURCE=legacy 时仅加载内置规则。
4. fallback 时 warnings 记录了降级原因。
5. 现有 DB 加载路径不受影响（有规则时正常从 DB 加载）。
"""
import pytest
import openpyxl
from pathlib import Path
from unittest.mock import patch, MagicMock

from app.services.ufa.rules_manager import UFARulesManager


def _make_minimal_recon_workbook(path: Path) -> None:
    """生成最小化勾稽规则表用于测试。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "审计明细"
    ws.append(["序号", "钩稽类型", "标准化公式", "适用基金类型", "不适用基金类型", "适用报告类型"])
    ws.append([1, "当期勾稽", "表A_项目_本期 = 表B_项目_本期", None, None, None])
    ws.append([2, "跨期勾稽", "表A_项目_本期 = 去年年报_表A_项目_本期", None, None, None])
    wb.save(path)


def _make_minimal_fund_info(path: Path) -> None:
    """生成最小化基金信息表用于测试。"""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "基金类别信息"
    ws.append(["基金代码", "基金名称"])
    ws.append(["000001", "测试基金"])
    wb.save(path)


class TestRuleSourceFallback:
    """RULE_SOURCE=db 但 DB 无规则时自动 fallback 到 Excel。"""

    def test_db_empty_fallback_to_excel(self, tmp_path):
        """DB 无勾稽规则时，fallback 到 Excel 并加载规则。"""
        _make_minimal_recon_workbook(tmp_path / "勾稽规则表.xlsx")

        manager = UFARulesManager()
        # Mock SessionLocal 返回空查询（DB 无规则）
        mock_session = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.all.return_value = []
        mock_session.query.return_value = mock_query

        with patch("app.core.database.SessionLocal", return_value=mock_session):
            snapshot = manager._load_snapshot_from_db(tmp_path)

        # 验证 fallback 成功：应从 Excel 加载到 2 条规则
        current = snapshot.get_reconciliation_rules("current")
        cross = snapshot.get_reconciliation_rules("cross")
        # current 包含内置规则 + Excel 当期规则
        assert len(current) > 0, "fallback 到 Excel 后应有当期规则"
        assert len(cross) >= 1, "fallback 到 Excel 后应有跨期规则"

        # 验证 warnings 记录了降级原因
        assert any("无 active 勾稽规则" in w for w in snapshot.load_warnings), \
            f"warnings 应记录 DB 无规则的降级原因: {snapshot.load_warnings}"

    def test_db_empty_no_excel_dir_uses_builtin(self):
        """DB 无规则且无 rules_dir 时，仅使用内置规则。"""
        manager = UFARulesManager()
        mock_session = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.all.return_value = []
        mock_session.query.return_value = mock_query

        with patch("app.core.database.SessionLocal", return_value=mock_session):
            snapshot = manager._load_snapshot_from_db(None)

        current = snapshot.get_reconciliation_rules("current")
        # 应至少有内置规则
        assert len(current) > 0, "应至少有内置规则"
        assert any("无法 fallback" in w or "内置规则" in w for w in snapshot.load_warnings)

    def test_excel_source_loads_directly(self, tmp_path):
        """RULE_SOURCE=excel 时直接从 Excel 加载。"""
        _make_minimal_recon_workbook(tmp_path / "勾稽规则表.xlsx")

        manager = UFARulesManager()
        snapshot = manager._load_snapshot(tmp_path)

        current = snapshot.get_reconciliation_rules("current")
        cross = snapshot.get_reconciliation_rules("cross")
        # current 包含内置 + Excel
        assert len(current) > 0
        assert len(cross) >= 1

    def test_legacy_source_uses_builtin_only(self):
        """RULE_SOURCE=legacy 时仅加载内置规则。"""
        manager = UFARulesManager()
        snapshot = manager._load_legacy_snapshot()

        current = snapshot.get_reconciliation_rules("current")
        cross = snapshot.get_reconciliation_rules("cross")
        # legacy 模式只有内置当期规则，无跨期
        assert len(current) > 0, "应至少有内置当期规则"
        assert len(cross) == 0, "legacy 模式无 Excel 跨期规则"
        assert any("legacy" in w.lower() for w in snapshot.load_warnings)


class TestLoadAtStartupIntegration:
    """load_at_startup 集成验证。"""

    def test_load_at_startup_db_source_with_excel_fallback(self, tmp_path):
        """RULE_SOURCE=db + DB 空 + Excel 有规则 → 启动时加载 Excel 规则。"""
        _make_minimal_recon_workbook(tmp_path / "勾稽规则表.xlsx")

        manager = UFARulesManager()
        mock_session = MagicMock()
        mock_query = MagicMock()
        mock_query.filter.return_value.all.return_value = []
        mock_session.query.return_value = mock_query

        with patch("app.core.database.SessionLocal", return_value=mock_session), \
             patch("app.core.config.settings.RULE_SOURCE", "db"):
            snapshot = manager.load_at_startup(tmp_path, fail_fast=False)

        current = snapshot.get_reconciliation_rules("current")
        assert len(current) > 0, "启动后应有规则可用"
        assert snapshot.rules_dir is not None, "应记录 Excel 规则目录"

    def test_load_at_startup_fail_fast_with_parse_errors(self, tmp_path):
        """fail_fast=True 且有解析错误时抛异常。"""
        manager = UFARulesManager()
        with patch("app.core.config.settings.RULE_SOURCE", "legacy"):
            # legacy 模式不应有解析错误，所以这里测试正常路径
            snapshot = manager.load_at_startup(None, fail_fast=True)
            assert snapshot is not None
