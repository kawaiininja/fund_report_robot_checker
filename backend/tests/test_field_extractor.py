"""Tests for field_extractor — column name resolution and period key generation.

Covers P0 fix: generic column names (列7) → semantic names mapping
for tables like 3.2.1 where the extraction rules Excel may not define
column_names for all data columns.

Covers commit 0f895f9 review fixes:
- split_col/split_keyword tables merge leading item-hierarchy columns
  when actual column count exceeds the rule's total_cols.
- Period suffix order is ``column_name + segment_period`` (e.g. 成本本年度).
- Heuristic guardrail prevents false-positive hierarchy merging.
- Header filter uses the raw item-column cell.
"""

import sys
from pathlib import Path
from types import SimpleNamespace

# Ensure fund_extractor is importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

import pytest

from fund_extractor.config.models import ExtractRule
from fund_extractor.extraction.field_extractor import (
    COLUMN_NAME_OVERRIDES,
    FieldExtractor,
    _resolve_column_name,
)
from fund_extractor.ufa.address import ExtractedField


class TestColumnNameOverrides:
    """P0: Column name override dict exists and has correct entries."""

    def test_overrides_dict_contains_321(self):
        """3.2.1 table should be in the overrides dict."""
        assert "3.2.1" in COLUMN_NAME_OVERRIDES, (
            f"Expected '3.2.1' key in COLUMN_NAME_OVERRIDES, got {list(COLUMN_NAME_OVERRIDES.keys())}"
        )

    def test_321_override_maps_col7_correctly(self):
        """列7 → 业绩表现标准差差额 for 3.2.1."""
        assert COLUMN_NAME_OVERRIDES["3.2.1"] == {"列7": "业绩表现标准差差额"}, (
            f"Expected {{'列7': '业绩表现标准差差额'}}, got {COLUMN_NAME_OVERRIDES['3.2.1']}"
        )


class TestResolveColumnName:
    """P0: _resolve_column_name maps generic column names to semantic names."""

    def test_known_override_returns_semantic_name_321(self):
        """列7 in 3.2.1 table → 业绩表现标准差差额."""
        result = _resolve_column_name(
            table_name="3.2.1 基金份额净值增长率及同期业绩比较基准",
            col_name="",
            col_idx=6,  # 0-based, 7th column
            has_multiple_data_cols=True,
        )
        assert result == "业绩表现标准差差额", (
            f"列7 in 3.2.1 should map to 业绩表现标准差差额, got {result!r}"
        )

    def test_known_override_returns_semantic_name_321_with_share(self):
        """列7 in 3.2.1 with share suffix still maps correctly."""
        result = _resolve_column_name(
            table_name="3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）",
            col_name="",
            col_idx=6,
            has_multiple_data_cols=True,
        )
        assert result == "业绩表现标准差差额"

    def test_non_matching_table_keeps_empty_name(self):
        """Tables NOT in override map keep empty column name."""
        result = _resolve_column_name(
            table_name="5.1 报告期末基金资产组合情况",
            col_name="",
            col_idx=3,
            has_multiple_data_cols=True,
        )
        assert result == ""

    def test_existing_column_name_is_preserved(self):
        """When column_name is already provided, it should NOT be overridden."""
        result = _resolve_column_name(
            table_name="3.2.1 基金份额净值增长率及同期业绩比较基准",
            col_name="业绩比较基准收益率标准差",
            col_idx=3,
            has_multiple_data_cols=True,
        )
        assert result == "业绩比较基准收益率标准差"

    def test_single_column_table_no_override(self):
        """Single-column tables don't generate 列N, no override needed."""
        result = _resolve_column_name(
            table_name="3.2.1 基金份额净值增长率及同期业绩比较基准",
            col_name="",
            col_idx=6,
            has_multiple_data_cols=False,
        )
        assert result == ""


class TestSplitTableItemHierarchy:
    """split_col/split_keyword tables merge extra leading columns into the item."""

    @pytest.fixture
    def extractor_with_split_rule(self):
        """FieldExtractor with a synthetic 7.4.7.2-like split rule."""
        rule = ExtractRule(
            table_name="7.4.7.2 交易性金融资产",
            total_cols=5,
            item_col="A",
            data_start_col="B",
            item_start_row=3,  # data rows start at 0-based row 2
            column_names=["成本", "公允价值", "应计利息", "减值准备"],
            split_col="A",
            split_keyword="上年度",
        )

        class FakeRules:
            @staticmethod
            def get_rule(report_type, table_name):
                return rule

        return FieldExtractor(FakeRules()), rule

    def test_split_table_merges_hierarchy_columns(self, extractor_with_split_rule):
        """A/B hierarchy columns merge into item; period suffix is 成本本年度 etc."""
        extractor, rule = extractor_with_split_rule
        grid = [
            ["项目", "成本", "公允价值", "应计利息", "减值准备", ""],
            ["", "", "", "", "", ""],
            ["债券", "交易所市场", "10", "20", "30", "40"],
            ["股票", "上交所", "50", "60", "70", "80"],
            ["上年度末", "", "", "", "", ""],
            ["债券", "交易所市场", "110", "210", "310", "410"],
            ["股票", "上交所", "510", "610", "710", "810"],
        ]

        fields = extractor.extract(
            report_type="年报",
            table_name=rule.table_name,
            share=None,
            sub_table=None,
            row_range=(0, len(grid)),
            col_range=(0, 6),
            grid=grid,
        )

        # All expected merged items exist.
        items = {f.item for f in fields}
        assert "债券交易所市场" in items
        assert "股票上交所" in items

        # Period keys use column-name-first order.
        periods = {f.period for f in fields}
        assert "成本本年度" in periods
        assert "公允价值本年度" in periods
        assert "成本上年度" in periods
        assert "公允价值上年度" in periods
        assert "本年度_成本" not in periods
        assert "上年度_公允价值" not in periods

        # No generic 列N keys should leak out.
        generic_keys = [f.ufa for f in fields if "列" in f.ufa]
        assert not generic_keys, f"Unexpected generic keys: {generic_keys}"

        # Sanity: values are taken from the correct data columns.
        bond_fv_current = next(
            f for f in fields
            if f.item == "债券交易所市场" and f.period == "公允价值本年度"
        )
        assert bond_fv_current.raw_value == "20"
        bond_cost_prior = next(
            f for f in fields
            if f.item == "债券交易所市场" and f.period == "成本上年度"
        )
        assert bond_cost_prior.raw_value == "110"

    def test_regular_split_table_no_merge(self, extractor_with_split_rule):
        """When actual_cols == total_cols, items are not merged."""
        extractor, rule = extractor_with_split_rule
        grid = [
            ["项目", "成本", "公允价值", "应计利息", "减值准备"],
            ["", "", "", "", ""],
            ["债券", "10", "20", "30", "40"],
            ["股票", "50", "60", "70", "80"],
            ["上年度末", "", "", "", ""],
            ["债券", "110", "210", "310", "410"],
            ["股票", "510", "610", "710", "810"],
        ]

        fields = extractor.extract(
            report_type="年报",
            table_name=rule.table_name,
            share=None,
            sub_table=None,
            row_range=(0, len(grid)),
            col_range=(0, 5),
            grid=grid,
        )

        items = {f.item for f in fields}
        assert "债券" in items
        assert "股票" in items
        assert "债券交易所市场" not in items

        bond_fv_current = next(
            f for f in fields
            if f.item == "债券" and f.period == "公允价值本年度"
        )
        assert bond_fv_current.raw_value == "20"

    def test_period_key_order_column_before_period(self, extractor_with_split_rule):
        """Period suffix is appended after column name, not before."""
        extractor, rule = extractor_with_split_rule
        grid = [
            ["项目", "成本", "公允价值", "", "", ""],
            ["", "", "", "", "", ""],
            ["债券", "交易所市场", "10", "20", "30", "40"],
        ]

        fields = extractor.extract(
            report_type="年报",
            table_name=rule.table_name,
            share=None,
            sub_table=None,
            row_range=(0, len(grid)),
            col_range=(0, 6),
            grid=grid,
        )

        assert all(
            not f.period.startswith(("本年度_", "上年度_")) for f in fields
        )
        assert any(f.period == "成本本年度" for f in fields)


class TestHeuristicGuardrail:
    """The column-count-difference heuristic is guarded against false positives."""

    @pytest.fixture
    def extractor_with_split_rule(self):
        """FieldExtractor with a synthetic split rule (total_cols=5)."""
        rule = ExtractRule(
            table_name="7.4.7.2 交易性金融资产",
            total_cols=5,
            item_col="A",
            data_start_col="B",
            item_start_row=3,
            column_names=["成本", "公允价值", "应计利息", "减值准备"],
            split_col="A",
            split_keyword="上年度",
        )

        class FakeRules:
            @staticmethod
            def get_rule(report_type, table_name):
                return rule

        return FieldExtractor(FakeRules()), rule

    def test_extra_item_columns_zero_when_total_cols_match(
        self, extractor_with_split_rule
    ):
        """If actual_cols <= total_cols, no hierarchy columns are inferred."""
        extractor, rule = extractor_with_split_rule
        grid = [
            ["项目", "成本", "公允价值", "应计利息", "减值准备"],
            ["债券", "10", "20", "30", "40"],
        ]
        extra = extractor._extra_item_columns(
            grid, rule, item_col=0, data_start=1, item_start=1
        )
        assert extra == 0

    def test_extra_item_columns_merges_when_labels_are_populated(
        self, extractor_with_split_rule
    ):
        """If the swallowed column is mostly text, merging is allowed."""
        extractor, rule = extractor_with_split_rule
        grid = [
            ["项目", "成本", "公允价值", "应计利息", "减值准备", ""],
            ["债券", "交易所市场", "10", "20", "30", "40"],
            ["股票", "上交所", "50", "60", "70", "80"],
        ]
        extra = extractor._extra_item_columns(
            grid, rule, item_col=0, data_start=1, item_start=1
        )
        assert extra == 1

    def test_extra_item_columns_rejects_empty_padding_columns(
        self, extractor_with_split_rule
    ):
        """Trailing empty cells must not be treated as item hierarchy."""
        extractor, rule = extractor_with_split_rule
        grid = [
            ["项目", "成本", "公允价值", "应计利息", "减值准备", ""],
            ["债券", "10", "20", "30", "40", ""],
            ["股票", "50", "60", "70", "80", ""],
        ]
        extra = extractor._extra_item_columns(
            grid, rule, item_col=0, data_start=1, item_start=1
        )
        assert extra == 0

    def test_extra_item_columns_rejects_sparse_data_columns(
        self, extractor_with_split_rule
    ):
        """If the candidate column is mostly empty in data rows, do not merge."""
        extractor, rule = extractor_with_split_rule
        grid = [
            ["项目", "成本", "公允价值", "应计利息", "减值准备", ""],
            ["债券", "", "10", "20", "30", "40"],
            ["股票", "上交所", "50", "60", "70", "80"],
            ["存款", "", "5", "6", "7", "8"],
        ]
        extra = extractor._extra_item_columns(
            grid, rule, item_col=0, data_start=1, item_start=1
        )
        assert extra == 0

    def test_extract_falls_back_when_guardrail_rejects_merge(
        self, extractor_with_split_rule
    ):
        """When the guardrail rejects merging, extraction proceeds without it."""
        extractor, rule = extractor_with_split_rule
        grid = [
            ["项目", "成本", "公允价值", "应计利息", "减值准备", ""],
            ["", "", "", "", "", ""],
            ["债券", "10", "20", "30", "40", ""],
            ["股票", "50", "60", "70", "80", ""],
        ]

        fields = extractor.extract(
            report_type="年报",
            table_name=rule.table_name,
            share=None,
            sub_table=None,
            row_range=(0, len(grid)),
            col_range=(0, 6),
            grid=grid,
        )

        # Without merging, B column is treated as data (cost).
        items = {f.item for f in fields}
        assert "债券" in items
        assert "债券交易所市场" not in items


class TestHeaderFilter:
    """Header-row filtering uses the raw item-column cell."""

    @pytest.fixture
    def extractor_with_split_rule(self):
        rule = ExtractRule(
            table_name="7.4.7.2 交易性金融资产",
            total_cols=5,
            item_col="A",
            data_start_col="B",
            item_start_row=2,
            column_names=["成本", "公允价值", "应计利息", "减值准备"],
            split_col="A",
            split_keyword="上年度",
        )

        class FakeRules:
            @staticmethod
            def get_rule(report_type, table_name):
                return rule

        return FieldExtractor(FakeRules()), rule

    def test_header_filter_uses_raw_item_column(self, extractor_with_split_rule):
        """A row with raw '项目' in item_col is filtered even after merging."""
        extractor, rule = extractor_with_split_rule
        grid = [
            ["项目", "成本", "公允价值", "应计利息", "减值准备", ""],
            ["债券", "交易所市场", "10", "20", "30", "40"],
        ]

        fields = extractor.extract(
            report_type="年报",
            table_name=rule.table_name,
            share=None,
            sub_table=None,
            row_range=(0, len(grid)),
            col_range=(0, 6),
            grid=grid,
        )

        assert not any(f.item == "项目成本" for f in fields)
        assert any(f.item == "债券交易所市场" for f in fields)


class TestPeriodKey:
    """Direct coverage of _period_key edge cases."""

    @pytest.fixture
    def extractor(self):
        class FakeRules:
            @staticmethod
            def get_rule(report_type, table_name):
                return None

        return FieldExtractor(FakeRules())

    def test_period_key_column_name_first_with_segment_period(self, extractor):
        assert extractor._period_key(
            segment_period="本年度",
            column_name="成本",
            col_idx=2,
            has_multiple_data_cols=True,
            include_segment_period=True,
        ) == "成本本年度"

    def test_period_key_generic_branch_column_name_first(self, extractor):
        """Generic 列N branch also puts the column name before the period."""
        assert extractor._period_key(
            segment_period="上年度",
            column_name="",
            col_idx=5,
            has_multiple_data_cols=True,
            include_segment_period=True,
        ) == "列6上年度"

    def test_period_key_no_segment_period_uses_column_name(self, extractor):
        assert extractor._period_key(
            segment_period="本年度",
            column_name="成本",
            col_idx=2,
            has_multiple_data_cols=True,
            include_segment_period=False,
        ) == "成本"

    def test_period_key_single_column_uses_segment_period(self, extractor):
        assert extractor._period_key(
            segment_period="本年度",
            column_name="",
            col_idx=0,
            has_multiple_data_cols=False,
            include_segment_period=True,
        ) == "本年度"


class TestMultiRuleColumnSelection:
    """同一表名配多条规则时，按实际表格列数选择（issue c96025c4 回归）。

    根因：份额变动表配了两条规则——单份额类别（total_cols=2, item_start_row=1,
    无表头行）与多份额类别（total_cols='X', item_start_row=2, row 0 为列名表头）。
    旧 loader 让后者覆盖前者，导致单份额类别季报的 row 0（报告期期初基金份额总额）
    被当表头跳过，触发「[提取缺失] 字段缺失」类问题。
    """

    @staticmethod
    def _build_rules(*rules: ExtractRule):
        from fund_extractor.config.extraction_rules import ExtractionRules

        er = ExtractionRules.__new__(ExtractionRules)
        er.config_dir = None
        er.rule_map = {"季报": {"6 开放式基金份额变动": list(rules)}}
        er.rule_31 = {}
        return er

    def _share_change_grid(self):
        """季报 6 号表（2 列、无表头行），row 0 即为数据。"""
        return [
            ["报告期期初基金份额总额", "727,138,424.48"],
            ["报告期期间基金总申购份额", "-"],
            ["减：报告期期间基金总赎回份额", "-"],
            ["报告期期间基金拆分变动份额（份额减少以“-”填列）", "-"],
            ["报告期期末基金份额总额", "727,138,424.48"],
        ]

    def test_single_share_table_picks_item_start_row_1_rule(self):
        """2 列表应选 total_cols=2 规则，row 0 数据不被跳过。"""
        rules = self._build_rules(
            ExtractRule(
                table_name="6 开放式基金份额变动",
                total_cols=2, item_col="A", data_start_col="B",
                item_start_row=1, column_names=["（份额一）"],
            ),
            ExtractRule(
                table_name="6 开放式基金份额变动",
                total_cols="X", item_col="A", data_start_col="B",
                item_start_row=2,
                column_names=["（份额一）", "（份额二）", "（份额三）", "（份额四）", "（份额五）"],
            ),
        )
        # 按列数选择：2 列 → total_cols=2 规则
        assert rules.get_rule_for_columns("季报", "6 开放式基金份额变动", 2).item_start_row == 1
        # 6 列 → total_cols='X' 规则
        assert rules.get_rule_for_columns("季报", "6 开放式基金份额变动", 6).item_start_row == 2

        extractor = FieldExtractor(rules, fund_share_count=1, report_type="季报")
        fields = extractor.extract(
            report_type="季报",
            table_name="6 开放式基金份额变动",
            share="（份额一）",
            sub_table=None,
            row_range=(0, 5),
            col_range=(0, 2),
            grid=self._share_change_grid(),
            table_index=7,
        )
        items = [f.item for f in fields]
        assert "报告期期初基金份额总额" in items, "row 0 数据不应被当表头跳过"
        assert len(fields) == 5

    def test_multi_share_table_still_skips_header_row(self):
        """多份额类别表（>2 列、有表头）仍应跳过 row 0 表头。"""
        rules = self._build_rules(
            ExtractRule(
                table_name="6 开放式基金份额变动",
                total_cols=2, item_col="A", data_start_col="B",
                item_start_row=1, column_names=["（份额一）"],
            ),
            ExtractRule(
                table_name="6 开放式基金份额变动",
                total_cols="X", item_col="A", data_start_col="B",
                item_start_row=2,
                column_names=["（份额一）", "（份额二）"],
            ),
        )
        # 4 列表：row 0 是表头（份额一/份额二），row 1+ 是数据
        grid = [
            ["项目", "（份额一）", "（份额二）"],
            ["报告期期初基金份额总额", "100.00", "200.00"],
            ["报告期期末基金份额总额", "150.00", "250.00"],
        ]
        extractor = FieldExtractor(rules, fund_share_count=2, report_type="季报")
        fields = extractor.extract(
            report_type="季报",
            table_name="6 开放式基金份额变动",
            share="（份额一）",
            sub_table=None,
            row_range=(0, 3),
            col_range=(0, 3),
            grid=grid,
            table_index=7,
        )
        items = [f.item for f in fields]
        # row 0 表头被跳过，数据行抽出
        assert "项目" not in items
        assert "报告期期初基金份额总额" in items

    def test_single_rule_fallback_unchanged(self):
        """只有一条规则时，get_rule_for_columns 直接返回，行为不变。"""
        only = ExtractRule(
            table_name="6 开放式基金份额变动",
            total_cols=2, item_col="A", data_start_col="B",
            item_start_row=1, column_names=["（份额一）"],
        )
        rules = self._build_rules(only)
        assert rules.get_rule_for_columns("季报", "6 开放式基金份额变动", 2) is only
        assert rules.get_rule("季报", "6 开放式基金份额变动") is only


class TestExtract31SingleShareSemi:
    """3.1 表单份额类别中报提取（issue ebf8a36d 回归）。

    根因：extract_31 的「借 data[0] 当第二行表头」启发式对单份额类别的
    中报/季报 3.1 表（单数据列、无份额名行）误把首行真实数据（本期已实现收益）
    当表头吃掉。该单元格随后被 generic_extractor 用源文字列名兜底提取，
    ufa 列名变成「报告期(日期)」而非「本期（份额一）」，与公式不匹配。
    """

    @staticmethod
    def _build_extractor(share_count: int = 1, report_type: str = "中报") -> FieldExtractor:
        from fund_extractor.config.extraction_rules import ExtractionRules

        er = ExtractionRules.__new__(ExtractionRules)
        er.config_dir = None
        er.rule_map = {}
        er.rule_31 = {}
        return FieldExtractor(er, fund_share_count=share_count, report_type=report_type)

    def _semi_31_table(self):
        """中报 3.1 表（单份额类别）：单行表头 + 单数据列，无份额名行。

        源文档（report 6da15f1f, table 5）实际结构。
        """
        headers = [["3.1.1 期间数据和指标", "报告期(2024年1月1日-2024年6月30日)"]]
        data = [
            ["本期已实现收益", "10,479,729.37"],
            ["本期利润", "15,196,206.18"],
            ["3.1.2 期末数据和指标", "报告期末(2024年6月30日)"],
            ["期末可供分配利润", "73,974,604.70"],
        ]
        return headers, data

    def test_first_data_row_not_eaten_as_header(self):
        """首行数据（本期已实现收益）不应被借作表头，应正常提取。"""
        extractor = self._build_extractor(share_count=1, report_type="中报")
        headers, data = self._semi_31_table()
        # header_offset=1 模拟源文档表头在 row 0、数据从 row 1 起
        fields = extractor.extract_31(
            headers=headers, data=data, table_index=5, header_offset=1,
        )
        items = [f.item for f in fields]
        assert "本期已实现收益" in items, (
            "本期已实现收益 被借表头吃掉，未进 extract_31 输出"
            "（issue ebf8a36d）"
        )

    def test_extracted_field_has_canonical_period_and_share(self):
        """修复后 ufa 应含标准化「本期」+「（份额一）」，而非源文字「报告期(日期)」。"""
        extractor = self._build_extractor(share_count=1, report_type="中报")
        headers, data = self._semi_31_table()
        fields = extractor.extract_31(
            headers=headers, data=data, table_index=5, header_offset=1,
        )
        realized = next(f for f in fields if f.item == "本期已实现收益")
        # build_ufa_key 顺序: table_share_item_period
        assert "（份额一）" in realized.ufa, f"ufa 缺份额标签: {realized.ufa}"
        assert realized.ufa.endswith("_本期"), f"ufa period 非本期: {realized.ufa}"
        assert "报告期" not in realized.ufa, f"ufa 误用源文字列名: {realized.ufa}"
        assert realized.numeric_value is not None
        assert realized.raw_value == "10,479,729.37"

    def test_source_row_preserved_for_first_data_row(self):
        """不借表头后，首行数据 source_row 应为 header_offset（=1），而非 header_offset+1。"""
        extractor = self._build_extractor(share_count=1, report_type="中报")
        headers, data = self._semi_31_table()
        fields = extractor.extract_31(
            headers=headers, data=data, table_index=5, header_offset=1,
        )
        realized = next(f for f in fields if f.item == "本期已实现收益")
        assert realized.source_row == 1, (
            f"source_row 应为 1（源文档 row 1），实际 {realized.source_row}"
        )

    def test_multi_share_two_row_header_unchanged(self):
        """多份额类别双行表头（年报）行为不变（回归保护）。"""
        extractor = self._build_extractor(share_count=2, report_type="年报")
        # 年报双行表头：R0=期间(年份), R1=份额名(A/C)
        headers = [
            ["3.1.1 期间数据和指标", "2025年", "2025年", "2024年", "2024年"],
            ["项目", "A类", "C类", "A类", "C类"],
        ]
        data = [
            ["本期已实现收益", "100.00", "200.00", "50.00", "60.00"],
            ["本期利润", "150.00", "250.00", "70.00", "80.00"],
        ]
        fields = extractor.extract_31(
            headers=headers, data=data, table_index=0, header_offset=2,
        )
        items = [f.item for f in fields]
        assert "本期已实现收益" in items
        assert "本期利润" in items
        # 双行表头不应借 data[0]，data_start_row = header_offset = 2
        realized = next(f for f in fields if f.item == "本期已实现收益")
        assert realized.source_row == 2


class TestExtract31SingleShareAnnual:
    """3.1 表单份额类别年报提取（华安安平 2024/2025 年报 5 条「提示」根因回归）。

    根因：单份额类别年报 3.1 表为单行表头（项目 | 2025年 | 2024年 | 2023年），
    有 3 个年度数据列（>1），ebf8a36d 的 data_col_count>1 守卫挡不住，
    仍把首行真实数据（本期已实现收益）借作份额名行吃掉。该行随后被
    generic_extractor 用源文字列名（绝对年份）兜底提取，ufa 变成
    「…_本期已实现收益_2025年」，与公式期望的「…_（份额一）_本期已实现收益_本年度」
    不匹配 → 跨期勾稽 UFA-13/33/34 全部 field_missing。
    """

    @staticmethod
    def _build_extractor(share_count: int = 1, report_type: str = "年报") -> FieldExtractor:
        from fund_extractor.config.extraction_rules import ExtractionRules

        er = ExtractionRules.__new__(ExtractionRules)
        er.config_dir = None
        er.rule_map = {}
        er.rule_31 = {}
        return FieldExtractor(er, fund_share_count=share_count, report_type=report_type)

    def _annual_31_table(self):
        """年报 3.1 表（单份额类别）：单行表头 + 3 个年度数据列，无份额名行。

        源文档（华安安平 2025 年报, table 5）实际结构。
        """
        headers = [["3.1.1 期间数据和指标", "2025年", "2024年", "2023年"]]
        data = [
            ["本期已实现收益", "17,018,341.55", "20,579,569.85", "26,272,814.71"],
            ["本期利润", "30,000,000.00", "25,000,000.00", "20,000,000.00"],
        ]
        return headers, data

    def test_first_data_row_not_eaten_as_header(self):
        """首行数据（本期已实现收益）不应被借作表头，应正常提取。"""
        extractor = self._build_extractor(share_count=1, report_type="年报")
        headers, data = self._annual_31_table()
        fields = extractor.extract_31(
            headers=headers, data=data, table_index=5, header_offset=1,
        )
        items = [f.item for f in fields]
        assert "本期已实现收益" in items, (
            "本期已实现收益 被借表头吃掉，未进 extract_31 输出"
            "（华安安平年报 UFA-13/33/34 提取缺失根因）"
        )

    def test_extracted_fields_use_relative_period_labels(self):
        """修复后 ufa 应含标准化相对期间（本年度/上年度/前年度）+（份额一），
        而非源文字绝对年份（2025年/2024年/2023年）。"""
        extractor = self._build_extractor(share_count=1, report_type="年报")
        headers, data = self._annual_31_table()
        fields = extractor.extract_31(
            headers=headers, data=data, table_index=5, header_offset=1,
        )
        realized = [f for f in fields if f.item == "本期已实现收益"]
        ufas = {f.ufa for f in realized}
        assert len(realized) == 3, f"应产出 3 个年度字段，实际 {len(realized)}: {ufas}"
        for f in realized:
            assert "（份额一）" in f.ufa, f"ufa 缺份额标签: {f.ufa}"
        assert any(u.endswith("_本年度") for u in ufas), f"缺本年度键: {ufas}"
        assert any(u.endswith("_上年度") for u in ufas), f"缺上年度键: {ufas}"
        assert any(u.endswith("_前年度") for u in ufas), f"缺前年度键: {ufas}"
        assert not any("2025年" in u or "2024年" in u or "2023年" in u for u in ufas), (
            f"ufa 误用源文字绝对年份: {ufas}"
        )


