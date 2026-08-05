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


from decimal import Decimal

from fund_extractor.reconciliation.missing_field_attribution import (
    REASON_RAW_TEXT_EMPTY,
    REASON_SOURCE_NOT_DISCLOSED,
    attribute_field_missing_results,
)
from fund_extractor.reconciliation.models import ReconciliationResult


def _missing_result(formula: str, missing: list[str]) -> ReconciliationResult:
    return ReconciliationResult(
        formula=formula,
        status="field_missing",
        left_value=Decimal("0"),
        right_value=Decimal("0"),
        missing_fields=missing,
    )


class TestAttributeFieldMissingResults:
    def test_all_fields_undisclosed_flips_to_skipped(self):
        result = _missing_result(
            "7.4.7.2 交易性金融资产_股票_公允价值本年度 = 去年报_7.4.7.18 其他费用_账户维护费_本年度",
            ["去年报_7.4.7.18 其他费用_账户维护费_本年度"],
        )
        corpora = {"run-hist": "7.4.7.18 其他费用 | 审计费用 | 100 |"}
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=corpora.get,
        )
        assert result.status == "skipped"
        assert result.attribution_reason == REASON_SOURCE_NOT_DISCLOSED
        assert "账户维护费" in result.message
        assert result.missing_fields  # 保留原缺失字段，便于追溯
        assert stats == {"field_missing_total": 1, "attributed_skipped": 1, "retained": 0}

    def test_disclosed_field_is_kept(self):
        result = _missing_result(
            "A = 7.4.7.18 其他费用_账户维护费_本年度",
            ["7.4.7.18 其他费用_账户维护费_本年度"],
        )
        corpora = {"run-cur": "7.4.7.18 其他费用 | 账户维护费 | 36,000.00 |"}
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=corpora.get,
        )
        assert result.status == "field_missing"
        assert result.attribution_reason is None
        assert stats == {"field_missing_total": 1, "attributed_skipped": 0, "retained": 1}

    def test_unmapped_prefix_conservative_keep(self):
        # 去年报_ 前缀无对应历史 run（防御分支）→ 保留并标记原因
        result = _missing_result("A = 去年报_X 表_字段", ["去年报_X 表_字段"])
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: "",
        )
        assert result.status == "field_missing"
        assert result.attribution_reason == "prefix_unmapped"
        assert stats["retained"] == 1

    def test_empty_corpus_conservative_keep(self):
        result = _missing_result("A = 去年报_X 表_字段", ["去年报_X 表_字段"])
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: "",
        )
        assert result.status == "field_missing"
        assert result.attribution_reason == REASON_RAW_TEXT_EMPTY

    def test_resolver_error_conservative_keep(self):
        def boom(run_id):
            raise RuntimeError("db down")

        result = _missing_result("A = 去年报_X 表_字段", ["去年报_X 表_字段"])
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=boom,
        )
        assert result.status == "field_missing"
        assert result.attribution_reason == "resolver_error"
        assert stats["retained"] == 1

    def test_self_prefix_uses_current_run_corpus(self):
        result = _missing_result(
            "中报_2.1 基金基本情况_基金主代码_（份额一） = 中报_2.1 基金基本情况_下属分级基金的交易代码_（份额一）",
            ["中报_2.1 基金基本情况_下属分级基金的交易代码_（份额一）"],
        )
        # 本期报告有"基金基本情况"表但无"下属分级基金的交易代码"行 → skip
        corpora = {"run-cur": "2.1 基金基本情况 基金主代码 040008"}
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens={"中报"},
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=corpora.get,
        )
        assert result.status == "skipped"
        assert result.attribution_reason == REASON_SOURCE_NOT_DISCLOSED
        assert stats["attributed_skipped"] == 1

    def test_mixed_fields_all_must_be_undisclosed(self):
        # 一个字段无披露、一个字段有披露 → 整行保留
        result = _missing_result(
            "A = B",
            [
                "去年报_7.4.7.18 其他费用_账户维护费_本年度",
                "7.4.7.18 其他费用_审计费用_本年度",
            ],
        )
        corpora = {
            "run-hist": "7.4.7.18 其他费用 | 审计费用 |",  # 历史报告无账户维护费
            "run-cur": "7.4.7.18 其他费用 | 审计费用 |",  # 本期有审计费用（有披露）
        }
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=corpora.get,
        )
        assert result.status == "field_missing"
        assert result.attribution_reason is None
        assert stats == {"field_missing_total": 1, "attributed_skipped": 0, "retained": 1}

    def test_multi_report_fields_all_undisclosed_flips(self):
        # 多字段分属不同历史报告、各自语料均无披露 → 整行 skip（GPT 审核 P8）
        result = _missing_result(
            "A = B",
            [
                "去年报_7.4.7.18 其他费用_账户维护费_本年度",
                "前年报_7.4.7.16 其他收入_基金转换费收入_本年度",
            ],
        )
        corpora = {
            "run-hist1": "7.4.7.18 其他费用 | 审计费用 |",   # 无账户维护费
            "run-hist2": "7.4.7.16 其他收入 | 利息收入 |",   # 无基金转换费收入
        }
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist1", "前年年报": "run-hist2"},
            current_run_id="run-cur",
            corpus_resolver=corpora.get,
        )
        assert result.status == "skipped"
        assert result.attribution_reason == REASON_SOURCE_NOT_DISCLOSED
        assert "账户维护费" in result.message and "基金转换费收入" in result.message
        assert stats == {"field_missing_total": 1, "attributed_skipped": 1, "retained": 0}

    def test_empty_table_term_conservative_keep_token_empty(self):
        # token 剥离章节号后无任何有效词 → token_empty 保守保留（GPT 审核 P6）
        result = _missing_result("A = 去年报_7.4.7", ["去年报_7.4.7"])
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: "非空语料，避免误入 raw_text_empty 分支",
        )
        assert result.status == "field_missing"
        assert result.attribution_reason == "token_empty"
        assert stats["retained"] == 1

    def test_non_field_missing_rows_untouched(self):
        failed = ReconciliationResult(formula="A = B", status="failed")
        stats = attribute_field_missing_results(
            [failed],
            self_prefix_tokens=set(),
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: "",
        )
        assert failed.status == "failed"
        assert failed.attribution_reason is None
        assert stats == {"field_missing_total": 0, "attributed_skipped": 0, "retained": 0}
