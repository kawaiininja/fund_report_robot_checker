"""report_rule_translator 单元测试（阶段 E）。

覆盖：AST 渲染往返、token 章节映射/前缀重写、尾部命中与不可译判定、
跨期连续性分类、中报 6.3 可比期间混用守卫、历史前缀保留。
"""

from __future__ import annotations

import json

import pytest

from fund_extractor.reconciliation.formula_parser import FormulaParser
from fund_extractor.reconciliation.report_rule_translator import (
    AMBIGUOUS,
    GENERATED,
    MISSING_TABLE,
    PARSE_FAILED,
    UNTRANSLATABLE,
    RuleTranslator,
    norm_tail,
    render_equation,
)

CANONICALS = {
    "version": "v1",
    "tables": {
        "7.1 资产负债表": {
            "body_key": "资产负债表",
            "annual_chapter": "7.1",
            "targets": {
                "中报": {
                    "table": "6.1 资产负债表", "chapter": "6.1",
                    "confidence": 1.0, "ambiguous_chapter": False, "chapters_seen": {"6.1": 10},
                    "tails": {
                        "direct": ["其他负债_上年度", "其他负债_本期末", "负债合计_上年度"],
                        "untranslatable_flow": [],
                        "unmatched": [],
                        "target_only": [],
                    },
                },
                "季报": None,
            },
        },
        "7.2 利润表": {
            "body_key": "利润表",
            "annual_chapter": "7.2",
            "targets": {
                "中报": {
                    "table": "6.2 利润表", "chapter": "6.2",
                    "confidence": 1.0, "ambiguous_chapter": False, "chapters_seen": {"6.2": 10},
                    "tails": {
                        "direct": ["四、净利润（净亏损以“-”号填列）_上年度"],
                        "untranslatable_flow": [],
                        "unmatched": [],
                        "target_only": [],
                    },
                },
                "季报": None,
            },
        },
        "7.3 净资产变动表": {
            "body_key": "净资产变动表",
            "annual_chapter": "7.3",
            "targets": {
                "中报": {
                    "table": "6.3 净资产变动表", "chapter": "6.3",
                    "confidence": 1.0, "ambiguous_chapter": False, "chapters_seen": {"6.3": 10},
                    "tails": {
                        "direct": [
                            "一、上期期末净资产_实收基金上年度",
                            "一、上期期末净资产_实收基金本年度",
                            "二、本期期初净资产_实收基金上年度",
                            "四、本期期末净资产_实收基金上年度",
                        ],
                        "untranslatable_flow": [],
                        "unmatched": [],
                        "target_only": [],
                    },
                },
                "季报": None,
            },
        },
        "7.4.7.7 实收基金": {
            "body_key": "实收基金",
            "annual_chapter": "7.4.7.7",
            "targets": {
                "中报": {
                    "table": "6.4.7.7 实收基金", "chapter": "6.4.7.7",
                    "confidence": 1.0, "ambiguous_chapter": False, "chapters_seen": {"6.4.7.7": 10},
                    "tails": {
                        # 抽取数据的份额标签在尾部（与规则的表头份额写法不同）
                        "direct": ["（份额一）_本期末_基金份额", "（份额一）_上年度末_基金份额"],
                        "untranslatable_flow": [],
                        "unmatched": [],
                        "target_only": [],
                    },
                },
                "季报": None,
            },
        },
        "2.1 基金基本情况": {
            "body_key": "基金基本情况",
            "annual_chapter": "2.1",
            "targets": {
                "中报": None,
                "季报": {
                    # 季报真实表名为同义词「基金产品概况」，重建时必须用目标措辞
                    "table": "2 基金产品概况", "chapter": "2",
                    "confidence": 1.0, "ambiguous_chapter": False, "chapters_seen": {"2": 9},
                    "tails": {
                        "direct": ["报告期末基金份额总额_（份额一）"],
                        "untranslatable_flow": [],
                        "unmatched": [],
                        "target_only": [],
                    },
                },
            },
        },
        "7.4.99 年报特有附注": {
            "body_key": "年报特有附注",
            "annual_chapter": "7.4.99",
            "targets": {"中报": None, "季报": None},
        },
    },
}


@pytest.fixture()
def translator(tmp_path):
    path = tmp_path / "canonicals.json"
    path.write_text(json.dumps(CANONICALS, ensure_ascii=False), encoding="utf-8")
    return RuleTranslator(path)


# ------------------------------------------------------------- 渲染往返

@pytest.mark.parametrize("formula", [
    "7.1 资产负债表_其他负债_上年度 = 去年报_7.1 资产负债表_其他负债_本年度",
    "ROUND(3.1 主要会计数据和财务指标_期末基金资产净值_本年度（份额一）/2.1 基金基本情况_份额总额_（份额一）,4)=3.1 主要会计数据和财务指标_期末基金份额净值_本年度（份额一）",
    "7.2 利润表_六、综合收益总额_上年度 = 7.2 利润表_四、净利润_上年度 + 7.2 利润表_五、其他综合收益_上年度",
    "(7.1 资产负债表_资产总计_本期末 + 7.1 资产负债表_其他资产_本期末)/7.1 资产负债表_负债合计_本期末 = 1",
    "7.3 净资产变动表_四、本期期末净资产_未分配利润上年度 = sum( 7.4.7.8 未分配利润（份额一）_上年度末_未分配利润合计)",
    "7.2 利润表_四、净利润_上年度 = 7.2 利润表_三、利润总额_上年度 - 7.2 利润表_减：所得税费用_上年度",
    "7.2 利润表_A_上年度 = 7.2 利润表_B_上年度 - 7.2 利润表_C_上年度 - 7.2 利润表_D_上年度",
])
def test_render_round_trip(formula):
    parser = FormulaParser()
    ast = parser.parse(formula)
    rendered = render_equation(ast)
    assert _shape(parser.parse(rendered)) == _shape(ast)


def _shape(eq):
    return (eq.left, eq.right)


def test_render_preserves_non_associative_ops():
    parser = FormulaParser()
    ast = parser.parse("7.2 利润表_A = 7.2 利润表_B - 7.2 利润表_C + 7.2 利润表_D")
    rendered = render_equation(ast)
    assert _shape(parser.parse(rendered)) == _shape(ast)


# ------------------------------------------------------------- norm_tail

def test_norm_tail_strips_share_labels():
    assert norm_tail("（份额一）_本期末_基金份额") == "本期末_基金份额"
    assert norm_tail("本期末_基金份额") == "本期末_基金份额"
    assert norm_tail("报告期末下属分级基金的份额总额_（份额二）") == "报告期末下属分级基金的份额总额"


# ------------------------------------------------------------- 章节映射与前缀

def test_translate_current_rule_to_semi(translator):
    res = translator.translate(
        "7.1 资产负债表_其他负债_本期末 = 7.1 资产负债表_其他负债_上年度",
        "当期勾稽", "1", "中报")
    assert res.classification == GENERATED
    assert res.formula == "中报_6.1 资产负债表_其他负债_本期末 = 中报_6.1 资产负债表_其他负债_上年度"


def test_translate_share_in_head_matches_share_in_tail(translator):
    res = translator.translate(
        "7.4.7.7 实收基金（份额一）_本期末_基金份额 = 7.4.7.7 实收基金（份额一）_上年度末_基金份额",
        "当期勾稽", "2", "中报")
    assert res.classification == GENERATED
    assert "中报_6.4.7.7 实收基金（份额一）_本期末_基金份额" in res.formula


def test_translate_missing_table(translator):
    res = translator.translate(
        "7.4.99 年报特有附注_合计_本年度 = 7.4.99 年报特有附注_明细_本年度",
        "当期勾稽", "3", "中报")
    assert res.classification == MISSING_TABLE


def test_translate_to_quarterly_missing(translator):
    res = translator.translate(
        "7.1 资产负债表_其他负债_本期末 = 7.1 资产负债表_其他负债_上年度",
        "当期勾稽", "1", "季报", quarter=1)
    assert res.classification == MISSING_TABLE


def test_parse_failure(translator):
    res = translator.translate("7.1 资产负债表_其他负债", "当期勾稽", "9", "中报")
    assert res.classification == PARSE_FAILED


def test_translate_uses_target_synonym_table_name(translator):
    # 季报表名「基金产品概况」是「基金基本情况」的同义词，公式必须用目标真实措辞，
    # 否则 dry-run 全部 field_missing；源份额标签（份额一）保留在表头。
    res = translator.translate(
        "2.1 基金基本情况（份额一）_报告期末基金份额总额_（份额一） = SUM(2.1 基金基本情况（份额一）_报告期末基金份额总额_（份额一）)",
        "当期勾稽", "7", "季报", quarter=1)
    assert res.classification == GENERATED
    assert "一季报_2 基金产品概况（份额一）" in res.formula
    assert "基金基本情况" not in res.formula


# ------------------------------------------------------------- 跨期分类

def test_cross_stock_rule_translatable(translator):
    res = translator.translate(
        "7.1 资产负债表_其他负债_上年度 = 去年报_7.1 资产负债表_其他负债_本年度",
        "跨期勾稽", "91", "中报")
    assert res.classification == GENERATED
    # 历史引用保留年报章节与前缀
    assert "去年报_7.1 资产负债表_其他负债_本年度" in res.formula
    assert "中报_6.1 资产负债表_其他负债_上年度" in res.formula


def test_cross_flow_rule_blocked(translator):
    # 中报 6.2 利润表「上年度」列为上年同期半年口径，与年报全年度不可比
    res = translator.translate(
        "7.2 利润表_四、净利润（净亏损以“-”号填列）_上年度 = 去年报_7.2 利润表_四、净利润（净亏损以“-”号填列）_本年度",
        "跨期勾稽", "99", "中报")
    assert res.classification == UNTRANSLATABLE
    assert "口径" in res.reason or "不可比" in res.reason


def test_cross_prior_year_start_allowed(translator):
    # 6.3 上年度列的「上期期末」= 上年初 = 去年报期末，连续性可比
    res = translator.translate(
        "7.3 净资产变动表_一、上期期末净资产_实收基金上年度 = 去年报_7.3 净资产变动表_一、上期期末净资产_实收基金本年度",
        "跨期勾稽", "113", "中报")
    assert res.classification == GENERATED


def test_cross_period_end_comparative_blocked(translator):
    # 6.3 上年度列的「本期期末」= 上年同期末（6月末）≠ 去年报期末（12月末）
    res = translator.translate(
        "7.3 净资产变动表_四、本期期末净资产_实收基金上年度 = 去年报_7.3 净资产变动表_四、本期期末净资产_实收基金本年度",
        "跨期勾稽", "119", "中报")
    assert res.classification == UNTRANSLATABLE


def test_cross_foreign_history_prefix_blocked(translator):
    res = translator.translate(
        "7.1 资产负债表_其他负债_上年度 = 中报_6.1 资产负债表_其他负债_本期末",
        "跨期勾稽", "200", "中报")
    assert res.classification == UNTRANSLATABLE
    assert "人工" in res.reason


# ------------------------------------------------------------- 中报 6.3 混用守卫

def test_semi_net_asset_change_internal_allowed(translator):
    res = translator.translate(
        "7.3 净资产变动表_一、上期期末净资产_实收基金上年度 = 7.3 净资产变动表_二、本期期初净资产_实收基金上年度",
        "当期勾稽", "95", "中报")
    assert res.classification == GENERATED


def test_semi_comparative_mixed_with_other_table_flagged(translator):
    # 6.3 上年度列与 7.4.7.7 上年度末混用：前者上年同期 6 月末，后者上年 12 月末
    res = translator.translate(
        "7.3 净资产变动表_四、本期期末净资产_实收基金上年度 = sum(7.4.7.7 实收基金（份额一）_上年度末_基金份额)",
        "当期勾稽", "99", "中报")
    assert res.classification == AMBIGUOUS
    assert "人工" in res.reason


# ------------------------------------------------------------- 日期括号归一

def test_norm_tail_strips_establish_date_paren():
    """中报抽取行标签带合同生效日期（基金合同生效日（2015年5月15日）…），
    规则写无日期形式（基金合同生效日…）；归一时剥日期括号两边才能命中。
    跨期 194/195 因此从「歧义」变为可生成。"""
    assert (
        norm_tail("基金合同生效日（2015年5月15日）基金份额总额_（份额一）")
        == norm_tail("基金合同生效日基金份额总额_（份额一）")
        == "基金合同生效日基金份额总额"
    )


def test_cross_rule_with_establish_date_tail_translatable(tmp_path):
    canonicals = {
        "version": "v1",
        "tables": {
            "10 开放式基金份额变动": {
                "body_key": "开放式基金份额变动",
                "annual_chapter": "10",
                "targets": {
                    "中报": {
                        "table": "9 开放式基金份额变动", "chapter": "9",
                        "confidence": 1.0, "ambiguous_chapter": False,
                        "chapters_seen": {"9": 24},
                        "tails": {
                            "direct": [
                                "基金合同生效日（2015年5月15日）基金份额总额_（份额一）",
                            ],
                            "untranslatable_flow": [],
                            "unmatched": [],
                            "target_only": [],
                        },
                    },
                    "季报": None,
                },
            },
        },
    }
    path = tmp_path / "canonicals.json"
    path.write_text(json.dumps(canonicals, ensure_ascii=False), encoding="utf-8")
    translator = RuleTranslator(path)
    res = translator.translate(
        "10 开放式基金份额变动_基金合同生效日基金份额总额_（份额一）"
        " = 去年报_10 开放式基金份额变动_基金合同生效日基金份额总额_（份额一）",
        "跨期勾稽", "194", "中报")
    assert res.classification == GENERATED
    assert (
        "中报_9 开放式基金份额变动_基金合同生效日基金份额总额_（份额一）"
        " = 去年报_10 开放式基金份额变动_基金合同生效日基金份额总额_（份额一）"
    ) == res.formula


def test_cross_rule_with_rolling_window_tail_untranslatable(translator):
    """G-中报-622/624 假阳性：当前侧「过去一年」是滚动窗口（中报=2023-07~2024-06
    十二个月），而左侧 (1+累计)/(1+去年报累计)-1 只是半年增量，口径天然不等；
    「自基金合同生效起至今」锚定生效日不受窗口平移影响，不在拦截范围。"""
    res = translator.translate(
        "(1 + 3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_自基金合同生效起至今_份额净值增长率)"
        " / (1 + 去年报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_自基金合同生效起至今_份额净值增长率) - 1"
        " = 3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_过去一年_份额净值增长率",
        "跨期勾稽", "622", "中报")
    assert res.classification == UNTRANSLATABLE
    assert "滚动窗口" in res.reason


def test_cross_rule_with_cumulative_tail_still_translatable(translator):
    # 「自基金合同生效起至今」锚定合同生效日，跨期等值有意义，不得误伤
    res = translator.translate(
        "7.1 资产负债表_其他负债_本期末 = 去年报_7.1 资产负债表_其他负债_本期末",
        "跨期勾稽", "990", "中报")
    assert res.classification == GENERATED
