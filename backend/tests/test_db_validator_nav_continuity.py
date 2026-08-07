"""CY-002 净值跨期检查修复（P3）。

回归背景：旧实现比较「本期期末净值 vs 上期期末净值」，阈值 0.01%——
期末净值逐期必然变动（Q1 增长 142 万恰为当季利润），但凡基金有盈亏
即误报；007213 安平 Q1/Q2 2025 两条「资产净值跨期衔接异常」即由此产生。
真正的「期初 vs 上期期末」衔接断言由 UFA 跨期勾稽（6.3 本期期初 vs
6.1 上年度末）承接，财务指标只含期末值无法推断期初。

修复：期末 vs 期末变动不再报异常；仅保留精确守卫——两期期末净值分毫不差
（实务几乎不可能），提示疑似本期列错抄上期列的提取错误（本次排查中
确实观察到 Q2 期初值错抄 2024 年报期末值的实例）。
"""

from unittest.mock import MagicMock

from app.services.db_validator import DBValidator, DBValidationResult


def _data(nav_end: str | None) -> dict:
    if nav_end is None:
        return {"financial_indicators": {"class_a": {"nav_end": None}}}
    return {"financial_indicators": {"class_a": {"nav_end": nav_end}}}


def test_nav_end_period_change_is_not_an_issue():
    """正常逐期变动（含大幅变动）不报异常——定开债基开放期赎回是真实业务。"""
    validator = DBValidator(db=MagicMock())
    result = DBValidationResult()
    validator._check_nav_end_continuity(
        _data("828,960,474.80"), _data("827,535,094.45"), result
    )
    assert result.issues == []
    assert result.checked_fields == 1


def test_nav_end_large_drop_is_not_an_issue():
    """巨额赎回（828M→200M, -76%）同样不是衔接异常。"""
    validator = DBValidator(db=MagicMock())
    result = DBValidationResult()
    validator._check_nav_end_continuity(
        _data("200,416,184.88"), _data("828,960,474.80"), result
    )
    assert result.issues == []


def test_identical_nav_end_flags_suspected_column_copy_error():
    """两期期末分毫不差 → 疑似提取列错位。"""
    validator = DBValidator(db=MagicMock())
    result = DBValidationResult()
    validator._check_nav_end_continuity(
        _data("828,960,474.80"), _data("828,960,474.80"), result
    )
    assert len(result.issues) == 1
    issue = result.issues[0]
    assert issue.rule_code == "CY-002"
    assert issue.severity == "warning"
    assert "列" in issue.title or "列" in (issue.description or "")


def test_missing_nav_end_skips_check():
    validator = DBValidator(db=MagicMock())
    result = DBValidationResult()
    validator._check_nav_end_continuity(_data(None), _data("100.00"), result)
    assert result.issues == []
    assert result.checked_fields == 0
