"""Tests for field_extractor — column name resolution and period key generation.

Covers P0 fix: generic column names (列7) → semantic names mapping
for tables like 3.2.1 where the extraction rules Excel may not define
column_names for all data columns.
"""

import sys
from pathlib import Path

# Ensure fund_extractor is importable
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from fund_extractor.extraction.field_extractor import (
    COLUMN_NAME_OVERRIDES,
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
