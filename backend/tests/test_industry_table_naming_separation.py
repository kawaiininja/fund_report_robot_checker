"""境内行业表与港股通积极投资表不得共用一条命名规则。

历史 HEAD 规则曾把季报 5.2.1/5.2.3、中报 7.2.1/7.2.3 写在同一行，
导致无港股通持仓时仍抽出幽灵 5.2.3，跨期 NZ 公式右值翻倍
（issue f9081f83 / 43496f84）。
"""

from __future__ import annotations

from pathlib import Path

import pytest

from fund_extractor.config.models import NamingRule
from fund_extractor.config.naming_rules import NamingRules
from fund_extractor.naming.keyword_matcher import KeywordMatcher
from fund_extractor.naming.table_namer import TableNamer

_REPO_XLSX = (
    Path(__file__).resolve().parents[2]
    / "docs"
    / "rule_engine"
    / "表格提取规则表.xlsx"
)

_DOMESTIC_Q = "5.2.1 报告期末按行业分类的境内股票投资组合"
_HK_Q = "5.2.3 报告期末按行业分类的投资组合（港股通积极投资）"
_DOMESTIC_SEMI = "7.2.1 报告期末按行业分类的境内股票投资组合"
_HK_SEMI = "7.2.3报告期末按行业分类的投资组合（港股通积极投资）"


def _dual_name_rules(rules: list[NamingRule]) -> list[NamingRule]:
    bad: list[NamingRule] = []
    for rule in rules:
        names = " ".join(rule.table_names)
        if (_DOMESTIC_Q in names and _HK_Q in names) or (
            _DOMESTIC_SEMI in names and _HK_SEMI in names
        ):
            bad.append(rule)
    return bad


@pytest.mark.skipif(not _REPO_XLSX.exists(), reason="表格提取规则表.xlsx missing")
def test_excel_naming_keeps_domestic_and_hk_industry_tables_separate():
    naming = NamingRules(_REPO_XLSX.parent)
    naming.load()
    for report_type in ("季报", "中报"):
        bad = _dual_name_rules(naming.get_rules(report_type))
        assert not bad, (
            f"{report_type} 命名规则仍把境内/港股通行业表写在同一行: "
            f"{[(r.keywords, r.table_names) for r in bad]}"
        )


def test_domestic_industry_blob_does_not_expand_to_hk_under_separated_rules():
    """分离后的关键词下，境内 CSRC 行业表只应命中 5.2.1。"""
    naming = NamingRules.__new__(NamingRules)
    naming.config_dir = None
    naming.rules = {
        "季报": [
            NamingRule(
                keywords=["代码", "行业类别", "公允价值"],
                table_names=[_DOMESTIC_Q],
            ),
            NamingRule(
                keywords=["行业类别", "公允价值", "非日常生活消费品", "通信服务"],
                table_names=[_HK_Q],
            ),
        ]
    }
    naming._index = __import__("collections").defaultdict(
        lambda: __import__("collections").defaultdict(list)
    )
    naming._build_index("季报", naming.rules["季报"])

    blob = (
        "代码 行业类别 公允价值（元） 占基金资产净值比例（%） "
        "制造业 1,846,820,679.20 合计 4,638,056,616.91"
    )
    matcher = KeywordMatcher(naming)
    best = matcher.match_best("季报", blob)
    assert best is not None
    expanded = [e.standard_name for e in TableNamer(naming).expand(6, best)]
    assert expanded == [_DOMESTIC_Q]


def test_legacy_dual_rule_would_expand_both_names():
    """锁定旧双表名规则的危险行为，防止误把两表重新合并。"""
    dual = NamingRule(
        keywords=["行业类别", "公允价值"],
        table_names=[_DOMESTIC_Q, _HK_Q],
    )
    expanded = [e.standard_name for e in TableNamer(NamingRules.__new__(NamingRules)).expand(6, dual)]
    assert expanded == [_DOMESTIC_Q, _HK_Q]
