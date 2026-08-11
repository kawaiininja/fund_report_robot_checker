"""Unit tests for Channel U passed-item chapter distribution helpers."""

from types import SimpleNamespace

from app.services.ufa.chapter_distribution import (
    UNCLASSIFIED_LABEL,
    build_passed_chapter_distribution,
    derive_chapter_from_formula,
)


def test_derive_chapter_from_formula_left_token():
    formula = (
        "[3.1 主要会计数据和财务指标_本期利润_本期] = "
        "[3.1 主要会计数据和财务指标_本期利润_上期]"
    )
    chapter, label = derive_chapter_from_formula(formula)
    assert chapter == "3.1"
    assert label == "3.1 主要会计数据和财务指标"


def test_derive_chapter_unparseable():
    chapter, label = derive_chapter_from_formula("1 = 1")
    assert chapter == ""
    assert label == UNCLASSIFIED_LABEL


def test_build_passed_chapter_distribution_only_counts_passed():
    rows = [
        SimpleNamespace(
            rule_code="UFA-1",
            formula="[3.1 主要会计数据和财务指标_A_本期] = [3.1 主要会计数据和财务指标_A_上期]",
            status="pass",
        ),
        SimpleNamespace(
            rule_code="UFA-2",
            formula="[3.1 主要会计数据和财务指标_B_本期] = [3.1 主要会计数据和财务指标_B_上期]",
            status="failed",
        ),
        SimpleNamespace(
            rule_code="UFA-3",
            formula="[7.4 净资产变动表_实收基金_本期] = [7.4 净资产变动表_实收基金_上期]",
            status="pass",
        ),
        SimpleNamespace(
            rule_code="UFA-EXTRACT-001",
            formula="[3.1 主要会计数据和财务指标_A_本期] = 0",
            status="pass",
        ),
        SimpleNamespace(
            rule_code="UFA-4",
            formula="not-a-formula",
            status="pass",
        ),
    ]
    dist = build_passed_chapter_distribution(rows)
    by_label = {item["label"]: item for item in dist}
    assert by_label["3.1 主要会计数据和财务指标"]["count"] == 1
    assert by_label["7.4 净资产变动表"]["count"] == 1
    assert by_label[UNCLASSIFIED_LABEL]["count"] == 1
    assert "failed" not in str(dist)
    assert dist[-1]["label"] == UNCLASSIFIED_LABEL
    assert dist[0]["label"].startswith("3.1")
