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
