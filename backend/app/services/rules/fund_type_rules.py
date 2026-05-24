"""
基金类型专属规则 — 货币基金(MM)、指数基金(IDX)、QDII

从 legacy_engine.py 拆分，使用 utils.py 的共享工具函数替代内部重复实现。
"""

import logging

from app.services.rule_models import RuleContext, IssueCandidate
from app.services.rules.registry import register_rule
from app.services.rules.utils import parse_num, approx_eq, pct, money, make_issue

logger = logging.getLogger(__name__)


# ---- 货币基金规则 ----

@register_rule("fund_type")
def rule_MM001_nav_equals_one(ctx: RuleContext) -> list[IssueCandidate]:
    """货币基金份额净值应等于 1.00 元"""
    if not ctx.is_money_fund:
        return []
    ed = ctx.extracted_data
    nav = parse_num(ed.get("nav_per_share"))
    if nav is None:
        return []
    if not approx_eq(nav, 1.0, abs_tol=0.001):
        return [make_issue(
            ctx, severity="danger",
            title="货币基金份额净值不等于1",
            description=f"份额净值 {nav}，应为 1.0000",
            diff_value=f"{nav} ≠ 1.0000",
        )]
    return []


@register_rule("fund_type")
def rule_MM004_no_fair_value_change(ctx: RuleContext) -> list[IssueCandidate]:
    """货币基金公允价值变动损益应为零"""
    if not ctx.is_money_fund:
        return []
    ed = ctx.extracted_data
    fvc = parse_num(ed.get("fair_value_change_profit"))
    if fvc is None:
        return []
    if not approx_eq(fvc, 0, abs_tol=1.0):
        return [make_issue(
            ctx, severity="warning",
            title="货币基金存在公允价值变动损益",
            description=f"公允价值变动损益 {money(fvc)}，货币基金应为零",
            diff_value=money(fvc),
        )]
    return []


@register_rule("fund_type")
def rule_MM003_no_stock_investment(ctx: RuleContext) -> list[IssueCandidate]:
    """货币基金不得投资股票"""
    if not ctx.is_money_fund:
        return []
    ed = ctx.extracted_data
    stock_val = parse_num(ed.get("stock_investment_value"))
    if stock_val is None:
        return []
    if stock_val > 0:
        return [make_issue(
            ctx, severity="danger",
            title="货币基金持有股票投资",
            description=f"股票投资公允价值 {money(stock_val)}，货币基金不得投资股票",
            diff_value=money(stock_val),
        )]
    return []


# ---- 指数基金规则 ----

@register_rule("fund_type")
def rule_IDX001_nav_precision(ctx: RuleContext) -> list[IssueCandidate]:
    """指数基金份额净值精度应与标的指数一致（通常4位小数）"""
    ed = ctx.extracted_data
    fund_type = ctx.fund_type or ""
    if "指数" not in fund_type and "ETF" not in fund_type:
        return []
    nav_str = str(ed.get("nav_per_share", ""))
    if not nav_str or nav_str in ("-", "—", "N/A"):
        return []
    try:
        decimal_places = len(nav_str.split(".")[1]) if "." in nav_str else 0
    except (IndexError, ValueError):
        return []
    if decimal_places < 4:
        return [make_issue(
            ctx, severity="info",
            title="指数基金净值精度不足",
            description=f"份额净值 {nav_str}，小数位 {decimal_places}，建议至少4位",
        )]
    return []


# ---- QDII 规则 ----

@register_rule("fund_type")
def rule_QD005_overseas_ratio(ctx: RuleContext) -> list[IssueCandidate]:
    """QDII 基金境外投资比例应≥基金资产的20%"""
    ed = ctx.extracted_data
    fund_type = ctx.fund_type or ""
    if "QDII" not in fund_type.upper():
        return []
    overseas_pct = parse_num(ed.get("overseas_investment_ratio"))
    if overseas_pct is None:
        return []
    if overseas_pct < 20:
        return [make_issue(
            ctx, severity="warning",
            title="QDII境外投资比例偏低",
            description=f"境外投资比例 {pct(overseas_pct)}，建议≥20%",
            diff_value=pct(overseas_pct),
        )]
    return []
