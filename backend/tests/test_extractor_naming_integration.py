"""P1-2 回归测试：验证提取器接入 ExtractionRules 配置。

验证目标（与修复预期严格对应）：
1. _validate_table_names_with_naming_rules 对已知表名不产生 warning。
2. 对未知表名记录 warning（非阻塞）。
3. naming_rules 不可用时安全跳过（不抛异常）。
4. channel_u_service 提取流程不因 naming_rules 校验而中断。
"""
import pytest
from pathlib import Path
from unittest.mock import patch, MagicMock
from types import SimpleNamespace

from app.services.channel_u_service import _validate_table_names_with_naming_rules
from app.services.ufa.config.extraction_rules import TableNamingRules
from app.services.ufa.config.models import ReportType, NamingRule


def _make_snapshot_with_naming(tmp_path: Path) -> SimpleNamespace:
    """构造含 naming_rules 的 snapshot mock。"""
    naming = TableNamingRules(tmp_path)
    naming._rules = {
        ReportType.ANNUAL: [
            NamingRule(
                keywords=["基金名称", "基金主代码"],
                table_names=["2.1 基金基本情况", "3.1 主要会计数据和财务指标"],
            ),
        ],
    }
    extraction_rules = SimpleNamespace()
    extraction_rules.naming_rules = naming

    return SimpleNamespace(
        extraction_rules=extraction_rules,
        rules_dir=tmp_path,
    )


def _make_field(table_name: str, item: str = "测试项目") -> SimpleNamespace:
    return SimpleNamespace(
        table_name=table_name,
        item=item,
        period="本年度",
        raw_value="123",
        ufa=f"{table_name}_{item}_本年度",
        share=None,
        sub_table=None,
        column_name=None,
        numeric_value=None,
        source_table_index=0,
        source_row=0,
        source_col=0,
    )


class TestValidateTableNames:
    """_validate_table_names_with_naming_rules 校验逻辑。"""

    def test_known_table_names_no_warning(self, tmp_path, caplog):
        """已知表名不产生 warning。"""
        import logging
        snapshot = _make_snapshot_with_naming(tmp_path)
        fields = [
            _make_field("2.1 基金基本情况"),
            _make_field("3.1 主要会计数据和财务指标"),
        ]

        with caplog.at_level(logging.WARNING):
            _validate_table_names_with_naming_rules(fields, snapshot, "年报")

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 0, f"已知表名不应产生 warning: {warnings}"

    def test_unknown_table_names_logs_warning(self, tmp_path, caplog):
        """未知表名记录 warning（非阻塞）。"""
        import logging
        snapshot = _make_snapshot_with_naming(tmp_path)
        fields = [
            _make_field("2.1 基金基本情况"),
            _make_field("99.9 未知表格"),
        ]

        with caplog.at_level(logging.WARNING):
            _validate_table_names_with_naming_rules(fields, snapshot, "年报")

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 1
        assert "99.9 未知表格" in warnings[0].message

    def test_no_naming_rules_safe_skip(self, tmp_path):
        """naming_rules 不可用时安全跳过。"""
        snapshot = SimpleNamespace(
            extraction_rules=SimpleNamespace(naming_rules=None),
            rules_dir=tmp_path,
        )
        fields = [_make_field("任意表名")]
        # 不应抛异常
        _validate_table_names_with_naming_rules(fields, snapshot, "年报")

    def test_no_extraction_rules_safe_skip(self, tmp_path):
        """extraction_rules 为 None 时安全跳过。"""
        snapshot = SimpleNamespace(extraction_rules=None, rules_dir=tmp_path)
        fields = [_make_field("任意表名")]
        _validate_table_names_with_naming_rules(fields, snapshot, "年报")

    def test_empty_fields_no_warning(self, tmp_path, caplog):
        """空字段列表不产生 warning。"""
        import logging
        snapshot = _make_snapshot_with_naming(tmp_path)

        with caplog.at_level(logging.WARNING):
            _validate_table_names_with_naming_rules([], snapshot, "年报")

        warnings = [r for r in caplog.records if r.levelno == logging.WARNING]
        assert len(warnings) == 0

    def test_unknown_report_type_safe_skip(self, tmp_path):
        """未知报告类型安全跳过。"""
        snapshot = _make_snapshot_with_naming(tmp_path)
        fields = [_make_field("任意表名")]
        _validate_table_names_with_naming_rules(fields, snapshot, "未知类型")

    def test_naming_rules_empty_safe_skip(self, tmp_path):
        """naming_rules 规则为空时安全跳过。"""
        naming = TableNamingRules(tmp_path)
        naming._rules = {}  # 空规则
        snapshot = SimpleNamespace(
            extraction_rules=SimpleNamespace(naming_rules=naming),
            rules_dir=tmp_path,
        )
        fields = [_make_field("任意表名")]
        _validate_table_names_with_naming_rules(fields, snapshot, "年报")
