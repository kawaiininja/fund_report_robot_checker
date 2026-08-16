"""field_missing 归因纯函数测试（表驱动，不碰 DB）。"""

from fund_extractor.reconciliation.missing_field_attribution import (
    REASON_DISCLOSED_EMPTY,
    REASON_RAW_TEXT_EMPTY,
    REASON_SECTION_NOT_LOCATED,
    REASON_SOURCE_NOT_DISCLOSED,
    SECTION_DISCLOSED,
    SECTION_EMPTY,
    SECTION_ITEM_MISSING,
    SearchCorpus,
    SearchTerms,
    SectionText,
    attribute_field_missing_results,
    classify_section,
    extract_search_terms,
    field_is_disclosed,
    locate_section,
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

    def test_compound_amount_unit_is_generic(self):
        terms = extract_search_terms("5.11.3 其他资产构成_应收股利_金额（元）")
        assert terms.table_term == "其他资产构成"
        assert terms.item_terms == ("应收股利",)

    def test_proportion_column_is_generic(self):
        terms = extract_search_terms(
            "5.1 报告期末基金资产组合情况_权益投资_占基金总资产的比例"
        )
        assert terms.item_terms == ("权益投资",)
        terms2 = extract_search_terms(
            "5.1 报告期末基金资产组合情况_其中：股票_占基金总资产的比例"
        )
        assert terms2.item_terms == ("其中：股票",)

    def test_period_share_compound_is_generic(self):
        terms = extract_search_terms(
            "3.1 主要会计数据和财务指标_期末可供分配利润_本年度（份额一）"
        )
        assert terms.item_terms == ("期末可供分配利润",)

    def test_book_amount_is_not_generic(self):
        terms = extract_search_terms("7.4.7.7 实收基金_（份额一）_账面金额")
        assert "账面金额" in terms.item_terms

    def test_row_label_with_trailing_paren_is_not_generic(self):
        terms = extract_search_terms(
            '7.3 利润表_三、利润总额（亏损总额以“-”号填列）_本年度'
        )
        assert "三、利润总额（亏损总额以“-”号填列）" in terms.item_terms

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
            corpus_resolver=lambda rid: SearchCorpus.from_text(corpora.get(rid, "")),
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
            corpus_resolver=lambda rid: SearchCorpus.from_text(corpora.get(rid, "")),
        )
        assert result.status == "field_missing"
        assert result.attribution_reason is None
        assert stats == {"field_missing_total": 1, "attributed_skipped": 0, "retained": 1}

    def test_raw_fallback_does_not_join_toc_table_with_unrelated_body_term(self):
        """040038：目录的 5.1 标题不能和运作分析中的「基金投资」拼成披露。"""
        result = _missing_result(
            "一季报_5.1 报告期末基金资产组合情况_合计_金额"
            " = 一季报_5.1 报告期末基金资产组合情况_基金投资_金额",
            ["一季报_5.1 报告期末基金资产组合情况_基金投资_金额"],
        )
        corpus = SearchCorpus.from_text(
            "4.4 报告期内基金的投资策略和运作分析\n"
            "基金投资、交易部门讨论了组合安排。\n"
            "5.1 报告期末基金资产组合情况\n"
            "5.2 报告期债券回购融资情况\n"
        )
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens={"一季报", "1季度报"},
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: corpus,
        )
        assert result.status == "skipped"
        assert result.attribution_reason == REASON_SOURCE_NOT_DISCLOSED
        assert stats["attributed_skipped"] == 1

    def test_ratio_column_header_does_not_count_as_equity_disclosure(self):
        """货基 5.1 有列名「占基金总资产的比例」但无权益投资行 → skip（问题中心 375）。"""
        result = _missing_result(
            "一季报_5.1 报告期末基金资产组合情况_权益投资_占基金总资产的比例"
            " = 一季报_5.1 报告期末基金资产组合情况_其中：股票_占基金总资产的比例",
            [
                "一季报_5.1 报告期末基金资产组合情况_权益投资_占基金总资产的比例",
                "一季报_5.1 报告期末基金资产组合情况_其中：股票_占基金总资产的比例",
            ],
        )
        section = SectionText(
            "5.1 报告期末基金资产组合情况",
            "| 序号 | 项目 | 金额（元） | 占基金总资产的比例（%） |\n"
            "| 1 | 固定收益投资 | 70,451,659,104.45 | 40.45 |\n",
        )
        corpus = SearchCorpus(sections=(section,), raw_text=section.full_text)
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens={"一季报", "1季度报"},
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: corpus,
        )
        assert result.status == "skipped"
        assert result.attribution_reason == REASON_SOURCE_NOT_DISCLOSED
        assert stats["attributed_skipped"] == 1

    def test_amount_yuan_column_does_not_count_as_dividend_disclosure(self):
        """其他资产构成有列名「金额（元）」但无应收股利行 → skip（问题中心 477）。"""
        result = _missing_result(
            "一季报_5.11.3 其他资产构成_合计_金额（元）"
            " = 一季报_5.11.3 其他资产构成_应收股利_金额（元）",
            ["一季报_5.11.3 其他资产构成_应收股利_金额（元）"],
        )
        section = SectionText(
            "5.9.3 其他资产构成",
            "| 序号 | 名称 | 金额（元） |\n| 1 | 存出保证金 | 20,625.46 |\n| 7 | 合计 | 156,306.83 |\n",
        )
        corpus = SearchCorpus(sections=(section,), raw_text=section.full_text)
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens={"一季报", "1季度报"},
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: corpus,
        )
        assert result.status == "skipped"
        assert result.attribution_reason == REASON_SOURCE_NOT_DISCLOSED
        assert stats["attributed_skipped"] == 1

    def test_unmapped_prefix_conservative_keep(self):
        # 去年报_ 前缀无对应历史 run（防御分支）→ 保留并标记原因
        result = _missing_result("A = 去年报_X 表_字段", ["去年报_X 表_字段"])
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: SearchCorpus(),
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
            corpus_resolver=lambda rid: SearchCorpus(),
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
            corpus_resolver=lambda rid: SearchCorpus.from_text(corpora.get(rid, "")),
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
            corpus_resolver=lambda rid: SearchCorpus.from_text(corpora.get(rid, "")),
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
            corpus_resolver=lambda rid: SearchCorpus.from_text(corpora.get(rid, "")),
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
            corpus_resolver=lambda rid: SearchCorpus.from_text(
                "非空语料，避免误入 raw_text_empty 分支"
            ),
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
            corpus_resolver=lambda rid: SearchCorpus(),
        )
        assert failed.status == "failed"
        assert failed.attribution_reason is None
        assert stats == {"field_missing_total": 0, "attributed_skipped": 0, "retained": 0}


class TestSectionLocationAndClassification:
    def test_locate_by_section_number(self):
        sections = (SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "x"),)
        assert locate_section(sections, "5.2.1", "任意表级词").title.startswith("5.2.1")

    def test_locate_section_number_boundary_no_child_anchor(self):
        # 自查 P-A：5.2 不得锚到 5.2.1；6 不得锚到 6.4.7.8
        sections = (
            SectionText("5.2 报告期末按行业分类的股票投资组合", ""),
            SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "x"),
        )
        assert locate_section(sections, "5.2", "不存在表词").title.startswith("5.2 ")
        sections2 = (SectionText("6.4.7.8 未分配利润", "x"),)
        assert locate_section(sections2, "6", "开放式基金份额变动") is None

    def test_locate_falls_back_to_title_variant_when_number_drifts(self):
        # 012896 实证：地址章节号 7.4.7.18 vs 报告章节号 7.4.7.20
        sections = (SectionText("7.4.7.20 其他费用", "x"),)
        found = locate_section(sections, "7.4.7.18", "其他费用")
        assert found is not None and "其他费用" in found.title

    def test_locate_returns_none_when_no_match(self):
        assert locate_section((SectionText("1.1 基本情况", "x"),), "5.2.1", "不存在表") is None

    def test_classify_empty_full_text(self):
        sections = (SectionText("5.2 报告期末按行业分类的股票投资组合", ""),)
        assert classify_section(sections, sections[0], ()) == SECTION_EMPTY

    def test_classify_negative_declaration(self):
        sections = (SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "本基金本报告期末未持有股票。"),)
        assert classify_section(sections, sections[0], ()) == SECTION_EMPTY

    def test_classify_parent_section_merges_descendants(self):
        # 自查 P-B：父章节空 full_text，子章节有实质内容 → 不得判空
        sections = (
            SectionText("5.2 报告期末按行业分类的股票投资组合", ""),
            SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "| 制造业 | 100 |\n| 合计 | 100 |"),
        )
        assert classify_section(sections, sections[0], ()) == SECTION_DISCLOSED

    def test_classify_long_text_with_negative_word_not_empty(self):
        sections = (SectionText("7.1 资产负债表", "股票投资 100 " * 10 + "其中未持有至到期投资 0"),)
        assert classify_section(sections, sections[0], ("股票投资",)) != SECTION_EMPTY

    def test_classify_item_present_disclosed(self):
        sections = (SectionText("7.4.7.18 其他费用", "| 账户维护费 | 36,000.00 |"),)
        assert classify_section(sections, sections[0], ("账户维护费",)) == SECTION_DISCLOSED

    def test_classify_item_missing(self):
        sections = (SectionText("7.4.7.20 其他费用", "| 审计费用 | 80,000.00 |"),)
        assert classify_section(sections, sections[0], ("账户维护费",)) == SECTION_ITEM_MISSING

    def test_classify_no_item_terms_conservative_disclosed(self):
        # 无条目词可判 + 非空非负面 → 保守视为有披露（证据不足不 skip）
        sections = (SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "| 制造业 | 100 |\n| 合计 | 100 |"),)
        assert classify_section(sections, sections[0], ()) == SECTION_DISCLOSED

    def test_classify_mixed_substantive_and_negative_siblings_not_empty(self):
        # 对抗审查 A1：子树一真一空，合并后 ≤30 且含负面词——逐章节判定不得判空
        sections = (
            SectionText("5.2 报告期末按行业分类的股票投资组合", ""),
            SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "股票投资明细"),
            SectionText("5.2.2 报告期末按行业分类的境外股票投资组合", "本基金本报告期末未持有股票。"),
        )
        assert classify_section(sections, sections[0], ()) != SECTION_EMPTY

    def test_classify_all_negative_siblings_is_empty(self):
        # 逐章节均为短负面声明 → 空披露（合并 >30 也不影响判定）
        sections = (
            SectionText("5.2 报告期末按行业分类的股票投资组合", ""),
            SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "本基金本报告期末未持有股票。"),
            SectionText("5.2.2 报告期末按行业分类的境外股票投资组合", "本基金本报告期末未持有股票。"),
        )
        assert classify_section(sections, sections[0], ()) == SECTION_EMPTY

    def test_classify_footnote_not_treated_as_negative(self):
        # 对抗审查 A5：表格小字"注：—表示不适用"剥离后不判空
        sections = (SectionText("7.4.7.18 其他费用", "| 审计费用 | 80,000.00 |\n注：—表示不适用"),)
        assert classify_section(sections, sections[0], ("账户维护费",)) == SECTION_ITEM_MISSING

    def test_locate_fallback_prefers_exact_title_over_prefix_collision(self):
        # 对抗审查 A2："其他费用说明" 不得抢在 "其他费用" 前命中（分层择优）
        sections = (
            SectionText("7.4.7.21 其他费用说明", "不适用"),
            SectionText("7.4.7.20 其他费用", "| 账户维护费 | 36,000.00 |"),
        )
        found = locate_section(sections, "7.4.7.18", "其他费用")
        assert found is not None and found.title.startswith("7.4.7.20")

    def test_locate_region_conflict_rejected(self):
        # 对抗审查 A3：境内字段不得锚到境外章节（即使其先出现）
        sections = (
            SectionText("5.2.2 报告期末按行业分类的境外股票投资组合", "本基金本报告期末未持有股票。"),
            SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "| 制造业 | 100 |"),
        )
        found = locate_section(sections, None, "报告期末按行业分类的境内股票投资组合")
        assert found is not None and found.title.startswith("5.2.1")

    def test_locate_section_sign_number_anchor(self):
        # PDF 解析产物 § 编号等价锚定（实证 428/4151 章节为 § 编号）
        sections = (SectionText("§5.2.1 报告期末按行业分类的境内股票投资组合", "x"),)
        found = locate_section(sections, "5.2.1", "任意表级词")
        assert found is not None and found.title.startswith("§5.2.1")


class TestAttributionWithStructuredCorpus:
    def test_negative_declaration_section_flips_with_disclosed_empty(self):
        result = _missing_result(
            "7.4.7.2 交易性金融资产_股票_公允价值本年度 = 四季报_5.2.1 报告期末按行业分类的境内股票投资组合_合计_公允价值（元）",
            ["四季报_5.2.1 报告期末按行业分类的境内股票投资组合_合计_公允价值（元）"],
        )
        corpus = SearchCorpus(
            sections=(SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "本基金本报告期末未持有股票。"),),
            raw_text="",
        )
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"4季度报": "run-q4"},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: corpus,
        )
        assert result.status == "skipped"
        assert result.attribution_reason == REASON_DISCLOSED_EMPTY
        assert "未持有" in result.message or "空披露" in result.message
        assert stats == {"field_missing_total": 1, "attributed_skipped": 1, "retained": 0}

    def test_item_missing_in_matched_section_flips_source_not_disclosed(self):
        result = _missing_result(
            "A = 去年报_7.4.7.18 其他费用_账户维护费_本年度",
            ["去年报_7.4.7.18 其他费用_账户维护费_本年度"],
        )
        corpus = SearchCorpus(
            sections=(SectionText("7.4.7.20 其他费用", "| 审计费用 | 80,000.00 |"),),
            raw_text="",
        )
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: corpus,
        )
        assert result.status == "skipped"
        assert result.attribution_reason == REASON_SOURCE_NOT_DISCLOSED
        assert stats["attributed_skipped"] == 1

    def test_sections_missing_falls_back_to_raw_text(self):
        result = _missing_result(
            "A = 7.4.7.18 其他费用_账户维护费_本年度",
            ["7.4.7.18 其他费用_账户维护费_本年度"],
        )
        # sections 为空（实证存在：2025 年报 sections 缺失），raw_text 有该表及条目 → 真缺口保留
        # （raw_text 兜底沿用"表级词 AND 条目词"双命中，语料必须同时含表级词）
        corpus = SearchCorpus(sections=(), raw_text="7.4.7.18 其他费用 | 账户维护费 | 36,000.00 |")
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: corpus,
        )
        assert result.status == "field_missing"
        assert stats["retained"] == 1

    def test_corpus_fully_empty_conservative_keep(self):
        result = _missing_result("A = B 表_字段", ["B 表_字段"])
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: SearchCorpus(),
        )
        assert result.status == "field_missing"
        assert result.attribution_reason == REASON_RAW_TEXT_EMPTY

    def test_section_not_located_and_raw_text_empty_conservative_keep(self):
        # 对抗审查 A4：sections 非空、定位失败、raw_text 空 → 保守保留（误 skip 护栏）
        result = _missing_result(
            "A = 去年报_7.4.7.18 其他费用_账户维护费_本年度",
            ["去年报_7.4.7.18 其他费用_账户维护费_本年度"],
        )
        corpus = SearchCorpus(
            sections=(SectionText("7.4.7.20 费用", "| 账户维护费 | 36,000.00 |"),),
            raw_text="",
        )
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: corpus,
        )
        assert result.status == "field_missing"
        assert result.attribution_reason == REASON_SECTION_NOT_LOCATED
        assert stats["retained"] == 1

    def test_mixed_empty_and_undisclosed_combined_message(self):
        # spec §4 Step 4：同行走漏字段同时存在空披露与无披露时 message 并列两种依据
        result = _missing_result(
            "A = 去年报_5.2.1 报告期末按行业分类的境内股票投资组合_合计_公允价值（元） + 去年报_7.4.7.18 其他费用_账户维护费_本年度",
            [
                "去年报_5.2.1 报告期末按行业分类的境内股票投资组合_合计_公允价值（元）",
                "去年报_7.4.7.18 其他费用_账户维护费_本年度",
            ],
        )
        corpus = SearchCorpus(
            sections=(
                SectionText("5.2.1 报告期末按行业分类的境内股票投资组合", "本基金本报告期末未持有股票。"),
                SectionText("7.4.7.20 其他费用", "| 审计费用 | 80,000.00 |"),
            ),
            raw_text="",
        )
        stats = attribute_field_missing_results(
            [result],
            self_prefix_tokens=set(),
            history_run_ids={"去年年报": "run-hist"},
            current_run_id="run-cur",
            corpus_resolver=lambda rid: corpus,
        )
        assert result.status == "skipped"
        assert result.attribution_reason == REASON_DISCLOSED_EMPTY
        assert "5.2.1" in result.message  # 空披露章节依据
        assert "账户维护费" in result.message  # 无披露条目依据并列
        assert stats == {"field_missing_total": 1, "attributed_skipped": 1, "retained": 0}
