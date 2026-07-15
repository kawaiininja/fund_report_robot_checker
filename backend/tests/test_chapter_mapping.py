"""Tests for normalize_collected_table — table name normalization for fund registry comparison.

Covers:
- Share suffix stripping (（份额一）~（份额六）)
- Whitespace normalization (existing behavior)
- Chapter number remapping (中报 7.x → 6.x, 季报 8.x → 5.x)
- Table name alias matching (normalize_collected_table_fuzzy)
"""

from app.services.ufa.config.chapter_mapping import (
    normalize_collected_table,
    normalize_collected_table_fuzzy,
)


class TestNormalizeCollectedTable:
    """P1: Share suffix stripping for multi-share fund table comparison."""

    def test_strips_whitespace(self):
        """Existing behavior: strip leading/trailing whitespace."""
        assert normalize_collected_table("  3.1 主要财务指标  ", "季报") == "3.1 主要财务指标"

    def test_strips_share_one_suffix(self):
        """P1 fix: strip （份额一） suffix to match extracted table name."""
        result = normalize_collected_table(
            "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）",
            "季报",
        )
        assert result == "3.2.1 基金份额净值增长率及同期业绩比较基准", (
            f"Expected share suffix stripped, got: {result!r}"
        )

    def test_strips_share_two_suffix(self):
        """P1 fix: strip （份额二） suffix."""
        result = normalize_collected_table(
            "3.2.1 基金份额净值增长率及同期业绩比较基准（份额二）",
            "季报",
        )
        assert result == "3.2.1 基金份额净值增长率及同期业绩比较基准"

    def test_preserves_non_share_table_name(self):
        """Tables without share suffix should remain unchanged."""
        result = normalize_collected_table(
            "5.1 报告期末基金资产组合情况",
            "季报",
        )
        assert result == "5.1 报告期末基金资产组合情况"

    def test_strips_all_share_suffixes(self):
        """Verify all six share suffix patterns (份额一 through 份额六)."""
        base = "3.2.1 基金份额净值增长率及同期业绩比较基准"
        for share_num in ["一", "二", "三", "四", "五", "六"]:
            result = normalize_collected_table(f"{base}（份额{share_num}）", "季报")
            assert result == base, (
                f"Failed to strip （份额{share_num}）: got {result!r}"
            )

    def test_handles_empty_string(self):
        """Empty string should return empty string."""
        assert normalize_collected_table("", "季报") == ""

    def test_handles_none_input(self):
        """None input should return empty string."""
        assert normalize_collected_table(None, "季报") == ""


class TestChapterRemapping:
    """P2: Chapter number remapping for 中报 and 季报."""

    def test_semi_7x_to_6x(self):
        """中报 registry 7.4.7.7 → extracted 6.4.7.7."""
        result = normalize_collected_table("7.4.7.7 实收基金（份额二）", "中报")
        assert result == "6.4.7.7 实收基金"

    def test_semi_8x_to_7x(self):
        """中报 8.x → 7.x."""
        result = normalize_collected_table("8.1 投资组合报告", "中报")
        assert result == "7.1 投资组合报告"

    def test_semi_9x_to_8x(self):
        """中报 9.x → 8.x."""
        result = normalize_collected_table("9.1 开放式基金份额变动", "中报")
        assert result == "8.1 开放式基金份额变动"

    def test_semi_10x_to_9x(self):
        """中报 10x → 9x (no dot prefix)."""
        result = normalize_collected_table("10 备查文件目录", "中报")
        assert result == "9 备查文件目录"

    def test_semi_no_share_suffix_with_remap(self):
        """Combined: share suffix strip + chapter remap."""
        result = normalize_collected_table("7.4.10.2.1 基金管理费", "中报")
        assert result == "6.4.10.2.1 基金管理费"

    def test_quarterly_8x_to_5x(self):
        """季报 8.x → 5.x."""
        result = normalize_collected_table("8.2 报告期内投资策略", "季报")
        assert result == "5.2 报告期内投资策略"

    def test_quarterly_21_to_2(self):
        """季报 2.1 → 2."""
        result = normalize_collected_table("2.1 基金产品概况", "季报")
        assert result == "2 基金产品概况"

    def test_annual_no_remap(self):
        """年报 should not be remapped."""
        result = normalize_collected_table("7.4.7.7 实收基金", "年报")
        assert result == "7.4.7.7 实收基金"


class TestNormalizeCollectedTableFuzzy:
    """P2: Fuzzy matching with table name aliases and prefix matching."""

    def test_exact_match(self):
        """Exact match should work as before."""
        cats = {"3.1 主要会计数据和财务指标", "6.4.7.7 实收基金"}
        result = normalize_collected_table_fuzzy(
            "3.1 主要会计数据和财务指标", "中报", cats,
        )
        assert result == "3.1 主要会计数据和财务指标"

    def test_alias_match_31_short_to_full(self):
        """Registry short name → extractor full name via alias."""
        cats = {
            "3.1 主要会计数据和财务指标",
            "6.1 资产负债表",
            "6.2 利润表",
        }
        result = normalize_collected_table_fuzzy(
            "3.1 主要财务指标", "中报", cats,
        )
        assert result == "3.1 主要会计数据和财务指标", (
            f"Expected alias match, got: {result!r}"
        )

    def test_chapter_remap_match(self):
        """Registry 7.x → extracted 6.x via chapter remap."""
        cats = {"6.4.7.7 实收基金", "6.4.7.8 未分配利润"}
        result = normalize_collected_table_fuzzy(
            "7.4.7.7 实收基金（份额二）", "中报", cats,
        )
        assert result == "6.4.7.7 实收基金"

    def test_no_match_returns_none(self):
        """Truly missing table returns None."""
        cats = {"6.1 资产负债表"}
        result = normalize_collected_table_fuzzy(
            "9.9 不存在的表", "中报", cats,
        )
        assert result is None
