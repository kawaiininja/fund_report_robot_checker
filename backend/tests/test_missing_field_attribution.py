"""field_missing 归因纯函数测试（表驱动，不碰 DB）。"""

from fund_extractor.reconciliation.missing_field_attribution import (
    SearchTerms,
    extract_search_terms,
    field_is_disclosed,
    normalize_search_text,
    split_field_token,
    table_term_variants,
)


class TestSplitFieldToken:
    def test_history_alias_prefix(self):
        assert split_field_token("去年报_7.4.7.18 其他费用_账户维护费_本年度") == (
            "去年报",
            "7.4.7.18 其他费用_账户维护费_本年度",
        )

    def test_history_canonical_prefix(self):
        assert split_field_token("4季度报_5.2.1 表_合计") == ("4季度报", "5.2.1 表_合计")

    def test_self_alias_prefix(self):
        assert split_field_token("四季报_6 开放式基金份额变动_合计") == (
            "四季报",
            "6 开放式基金份额变动_合计",
        )

    def test_no_prefix(self):
        assert split_field_token("7.1 资产负债表_股票投资_本年度") == (
            None,
            "7.1 资产负债表_股票投资_本年度",
        )

    def test_prefix_inside_address_not_stripped(self):
        # 前缀必须出现在 token 开头才剥离
        assert split_field_token("7.1 去年报_字段") == (None, "7.1 去年报_字段")


class TestExtractSearchTerms:
    def test_strips_section_number_and_generic_segments(self):
        terms = extract_search_terms("7.4.7.18 其他费用_账户维护费_本年度")
        assert terms.table_term == "其他费用"
        assert terms.item_terms == ("账户维护费",)

    def test_table_only_after_stopwords(self):
        terms = extract_search_terms(
            "5.2.1 报告期末按行业分类的境内股票投资组合_合计_公允价值（元）"
        )
        assert terms.table_term == "报告期末按行业分类的境内股票投资组合"
        assert terms.item_terms == ()

    def test_share_suffix_dropped(self):
        terms = extract_search_terms("6 开放式基金份额变动_报告期期初基金份额总额_（份额一）")
        assert terms.table_term == "开放式基金份额变动"
        assert terms.item_terms == ("报告期期初基金份额总额",)

    def test_all_generic_item_segments(self):
        terms = extract_search_terms("8.1 期末基金资产组合情况_权益投资_金额")
        assert terms.table_term == "期末基金资产组合情况"
        assert terms.item_terms == ("权益投资",)

    def test_empty_address(self):
        assert extract_search_terms("") == SearchTerms("", ())
        assert extract_search_terms("7.4.7") == SearchTerms("", ())


class TestNormalizeSearchText:
    def test_strips_whitespace_and_markdown_pipes(self):
        assert normalize_search_text("| 账户维护费 | 36,000.00 |\n其他") == "账户维护费36,000.00其他"

    def test_none_and_empty(self):
        assert normalize_search_text("") == ""
        assert normalize_search_text(None) == ""


class TestTableTermVariants:
    def test_full_term_only_when_no_prefix_no_region(self):
        assert table_term_variants("其他费用") == ["其他费用"]

    def test_strips_leading_generic_prefix(self):
        variants = table_term_variants("报告期末按行业分类的境内股票投资组合")
        assert variants[0] == "报告期末按行业分类的境内股票投资组合"
        assert "按行业分类的境内股票投资组合" in variants

    def test_strips_region_marker(self):
        variants = table_term_variants("报告期末按行业分类的境内股票投资组合")
        assert "按行业分类的股票投资组合" in variants

    def test_no_duplicate_variants(self):
        variants = table_term_variants("期末基金资产组合情况")
        assert len(variants) == len(set(variants))


class TestFieldIsDisclosed:
    def test_table_and_item_hit(self):
        corpus = normalize_search_text("7.4.7.18 其他费用 | 账户维护费 | 100 |")
        assert field_is_disclosed(SearchTerms("其他费用", ("账户维护费",)), corpus) is True

    def test_table_hit_item_miss(self):
        corpus = normalize_search_text("7.4.7.18 其他费用 | 审计费用 | 100 |")
        assert field_is_disclosed(SearchTerms("其他费用", ("账户维护费",)), corpus) is False

    def test_table_miss(self):
        corpus = normalize_search_text("7.4.7.18 其他费用 | 账户维护费 | 100 |")
        assert field_is_disclosed(
            SearchTerms("报告期末按行业分类的境内股票投资组合", ()), corpus
        ) is False

    def test_variant_hit_wording_without_region(self):
        # 001071 中报实证：标题为「报告期末按行业分类的股票投资组合」（无"境内"）
        corpus = normalize_search_text("7.2 报告期末按行业分类的股票投资组合 44")
        assert field_is_disclosed(
            SearchTerms("报告期末按行业分类的境内股票投资组合", ()), corpus
        ) is True

    def test_region_variant_does_not_cross_match(self):
        # 变体 3 不得命中"境外"表（连续子串语义）
        corpus = normalize_search_text("报告期末按行业分类的境外股票投资组合")
        assert field_is_disclosed(
            SearchTerms("报告期末按行业分类的境内股票投资组合", ()), corpus
        ) is False

    def test_empty_table_term_conservative_keep(self):
        assert field_is_disclosed(SearchTerms("", ()), "任何语料") is True

    def test_empty_corpus(self):
        assert field_is_disclosed(SearchTerms("其他费用", ("账户维护费",)), "") is False
