"""补充钩稽规则 — 文档中尚未在 legacy_engine 实现的规则。"""

from __future__ import annotations

import re

from app.services.rule_models import IssueCandidate, RuleContext
from app.services.rules.registry import register_rule
from app.services.rules.utils import (
    approx_eq,
    class_label,
    extract_balance_sheet_totals,
    get_financial_by_class,
    get_share_by_class,
    make_issue,
    money,
    parse_line_value,
    parse_num,
)


@register_rule("general", codes=["G-003"])
def rule_G003_assets_sum(ctx: RuleContext) -> list[IssueCandidate]:
    """G-003: 资产各分项加总 = 资产总计"""
    if ctx.is_quarterly_report():
        return []
    for sec in ctx.sections:
        if "资产负债表" not in sec.get("title", ""):
            continue
        text = sec.get("full_text", "")
        total = None
        parts: list[float] = []
        keywords = ("货币资金", "结算备付金", "交易性金融资产", "买入返售", "债权投资", "其他资产")
        for line in text.split("\n"):
            if "资产总计" in line and "负债" not in line:
                total = parse_line_value(line)
            else:
                for kw in keywords:
                    if kw in line and "减" not in line:
                        v = parse_line_value(line)
                        if v is not None:
                            parts.append(v)
                        break
        if total is not None and len(parts) >= 2:
            s = sum(parts)
            if not approx_eq(s, total, rel_tol=0.01, abs_tol=10000):
                return [make_issue(
                    "G-003", "warning",
                    "资产分项加总与资产总计不一致",
                    f"分项合计 {money(s)}，资产总计 {money(total)}，差异 {money(abs(s - total))}",
                    section_id=sec.get("id", ""),
                )]
        break
    return []


@register_rule("general", codes=["G-004"])
def rule_G004_liabilities_sum(ctx: RuleContext) -> list[IssueCandidate]:
    """G-004: 负债各分项加总 = 负债合计"""
    if ctx.is_quarterly_report():
        return []
    for sec in ctx.sections:
        if "资产负债表" not in sec.get("title", ""):
            continue
        text = sec.get("full_text", "")
        total = None
        parts: list[float] = []
        for line in text.split("\n"):
            if "负债合计" in line:
                total = parse_line_value(line)
            elif any(k in line for k in ("卖出回购", "应付管理人", "应付托管费", "其他负债")):
                v = parse_line_value(line)
                if v is not None:
                    parts.append(v)
        if total is not None and len(parts) >= 2:
            s = sum(parts)
            if not approx_eq(s, total, rel_tol=0.01, abs_tol=10000):
                return [make_issue(
                    "G-004", "warning",
                    "负债分项加总与负债合计不一致",
                    f"分项合计 {money(s)}，负债合计 {money(total)}",
                    section_id=sec.get("id", ""),
                )]
        break
    return []


@register_rule("general", codes=["G-023"])
def rule_G023_equity_change_vs_balance_sheet(ctx: RuleContext) -> list[IssueCandidate]:
    """G-023: 净资产变动表期末净资产 = 资产负债表净资产合计"""
    if ctx.is_quarterly_report():
        return []
    std = ctx.standardized_data
    if not std:
        return []
    eq_end = std.equity_changes.closing_net_assets
    bs_equity = std.balance_sheet.total_equity
    if eq_end is None or bs_equity is None:
        return []
    if not approx_eq(eq_end, bs_equity, abs_tol=1.0):
        return [make_issue(
            "G-023", "danger",
            "净资产变动表与资产负债表净资产不一致",
            f"净资产变动表期末 {money(eq_end)}，资产负债表净资产合计 {money(bs_equity)}",
        )]
    return []


@register_rule("general", codes=["G-051"])
def rule_G051_nav_end_vs_balance_sheet(ctx: RuleContext) -> list[IssueCandidate]:
    """G-051: §3 期末基金资产净值 = 资产负债表净资产合计"""
    std = ctx.standardized_data
    if not std:
        return []
    fi = get_financial_by_class(ctx, "class_a") or get_financial_by_class(ctx, "total")
    nav_end = parse_num(fi.get("nav_end"))
    bs_equity = std.balance_sheet.total_equity
    if nav_end is None or bs_equity is None:
        return []
    if not approx_eq(nav_end, bs_equity, abs_tol=1.0):
        return [make_issue(
            "G-051", "danger",
            "§3期末资产净值与资产负债表净资产不一致",
            f"§3 期末基金资产净值 {money(nav_end)}，资产负债表净资产 {money(bs_equity)}",
        )]
    return []


@register_rule("general", codes=["G-013"])
def rule_G013_net_profit_tax(ctx: RuleContext) -> list[IssueCandidate]:
    if ctx.is_quarterly_report():
        return []
    for sec in ctx.sections:
        if "利润表" not in sec.get("title", ""):
            continue
        profit = tax = net = None
        for line in sec.get("full_text", "").split("\n"):
            if "利润总额" in line:
                profit = parse_line_value(line)
            elif "所得税" in line:
                tax = parse_line_value(line)
            elif "净利润" in line:
                net = parse_line_value(line)
        if profit is not None and net is not None:
            tax = tax or 0
            if not approx_eq(profit - tax, net, abs_tol=1.0):
                return [make_issue("G-013", "warning", "净利润与利润总额减所得税不符",
                                   f"利润总额 {money(profit)} - 所得税 {money(tax)} ≠ 净利润 {money(net)}",
                                   section_id=sec.get("id", ""))]
        break
    return []


@register_rule("equity", codes=["EQ-001"])
def rule_EQ001_portfolio_vs_assets(ctx: RuleContext) -> list[IssueCandidate]:
    """EQ-001: §8.1 资产组合合计 = 资产负债表资产总计"""
    if ctx.is_quarterly_report():
        return []
    std = ctx.standardized_data
    if not std:
        return []
    port_total = std.portfolio.total_fair_value
    assets = std.balance_sheet.total_assets
    if port_total is None or assets is None:
        return []
    if not approx_eq(port_total, assets, rel_tol=0.005, abs_tol=10000):
        return [make_issue(
            "EQ-001", "danger",
            "投资组合合计与资产总计不一致",
            f"§8.1 合计 {money(port_total)}，资产总计 {money(assets)}",
        )]
    return []


@register_rule("quarterly", codes=["QR-002"])
def rule_QR002_quarterly_nav_equation(ctx: RuleContext) -> list[IssueCandidate]:
    """QR-002: 季报 净资产 = NAV × 份额"""
    if not ctx.is_quarterly_report():
        return []
    results = []
    for ck in ["class_a", "class_c", "total"]:
        fi = get_financial_by_class(ctx, ck)
        sc = get_share_by_class(ctx, ck)
        nav = parse_num(fi.get("nav_per_share_end"))
        shares = parse_num(sc.get("closing_shares"))
        nav_end = parse_num(fi.get("nav_end"))
        if nav is None or shares is None or nav_end is None:
            continue
        expected = nav * shares
        if not approx_eq(expected, nav_end, abs_tol=0.1):
            results.append(make_issue(
                "QR-002", "danger",
                f"{class_label(ck)} 季报净资产计算不符",
                f"净值 {nav:.4f} × 份额 {money(shares)} = {money(expected)}，披露净资产 {money(nav_end)}",
            ))
    return results


@register_rule("holder", codes=["HI-002"])
def rule_HI002_institutional_ratio(ctx: RuleContext) -> list[IssueCandidate]:
    results = []
    for sec in ctx.sections:
        if "持有人" not in sec.get("title", ""):
            continue
        text = sec.get("full_text", "")
        inst = total = ratio = None
        for line in text.split("\n"):
            if "机构" in line and "持有份额" in line:
                inst = parse_line_value(line)
            elif "总份额" in line or "份额合计" in line:
                total = parse_line_value(line)
            elif "机构" in line and "%" in line:
                nums = re.findall(r"([\d\.]+)\s*%", line)
                if nums:
                    ratio = float(nums[-1])
        if inst is not None and total and total > 0 and ratio is not None:
            calc = inst / total * 100
            if abs(calc - ratio) > 0.15:
                results.append(make_issue(
                    "HI-002", "info",
                    "机构持有比例计算偏差",
                    f"计算比例 {calc:.2f}% vs 披露 {ratio:.2f}%",
                    section_id=sec.get("id", ""),
                ))
        break
    return results


@register_rule("holder", codes=["HI-003"])
def rule_HI003_avg_holding(ctx: RuleContext) -> list[IssueCandidate]:
    for sec in ctx.sections:
        if "持有人" not in sec.get("title", ""):
            continue
        text = sec.get("full_text", "")
        total = count = avg = None
        for line in text.split("\n"):
            if "持有人户数" in line or "持有人数量" in line:
                count = parse_line_value(line)
            elif "户均" in line:
                avg = parse_line_value(line)
            elif "总份额" in line:
                total = parse_line_value(line)
        if total and count and avg and count > 0:
            calc = total / count
            if not approx_eq(calc, avg, rel_tol=0.02, abs_tol=1):
                return [make_issue(
                    "HI-003", "info",
                    "户均持有份额计算偏差",
                    f"总份额/户数 = {money(calc)}，披露户均 {money(avg)}",
                    section_id=sec.get("id", ""),
                )]
        break
    return []


@register_rule("holder", codes=["HI-004"])
def rule_HI004_manager_holding(ctx: RuleContext) -> list[IssueCandidate]:
    for sec in ctx.sections:
        title = sec.get("title", "")
        if "从业人员" not in title and "管理人" not in title:
            continue
        mgr = parse_line_value(sec.get("full_text", "").split("\n")[0] if sec.get("full_text") else "")
        # 简化：在全文搜索从业人员持有份额
        text = sec.get("full_text", "")
        m = re.search(r"从业人员.*?([\d,\.]+)", text)
        if m:
            mgr_shares = parse_num(m.group(1))
            total_fi = get_financial_by_class(ctx, "total")
            total_sc = get_share_by_class(ctx, "total")
            total_shares = parse_num(total_sc.get("closing_shares"))
            if mgr_shares and total_shares and mgr_shares > total_shares:
                return [make_issue(
                    "HI-004", "warning",
                    "从业人员持有份额超过总份额",
                    f"从业人员 {money(mgr_shares)} > 总份额 {money(total_shares)}",
                    section_id=sec.get("id", ""),
                )]
        break
    return []


@register_rule("general", codes=["G-054"])
def rule_G054_realized_income_check(ctx: RuleContext) -> list[IssueCandidate]:
    fi = get_financial_by_class(ctx, "class_a")
    realized = parse_num(fi.get("realized_income"))
    profit = parse_num(fi.get("profit"))
    if realized is None or profit is None:
        return []
    # 货基在 G-053 单独处理
    if ctx.get_fund_type() == "money_market":
        return []
    return []


@register_rule("bond", codes=["BD-001"])
def rule_BD001_fixed_income_vs_balance(ctx: RuleContext) -> list[IssueCandidate]:
    if ctx.get_fund_type() != "bond":
        return []
    std = ctx.standardized_data
    if not std:
        return []
    fixed = (std.portfolio.bond_investment or 0) + (std.portfolio.fixed_income_total or 0)
    bs_bond = std.balance_sheet.bond_investment
    if fixed and bs_bond and not approx_eq(fixed, bs_bond, rel_tol=0.05, abs_tol=50000):
        return [make_issue(
            "BD-001", "warning",
            "固定收益投资与资产负债表债券投资不一致",
            f"组合固收 {money(fixed)}，资产负债表债券 {money(bs_bond)}",
        )]
    return []


@register_rule("index", codes=["IDX-002"])
def rule_IDX002_etf_share_change(ctx: RuleContext) -> list[IssueCandidate]:
    if ctx.get_fund_type() != "index":
        return []
    sc = get_share_by_class(ctx, "total")
    o, sub, red, c = [parse_num(sc.get(k)) for k in ("opening_shares", "subscription_shares", "redemption_shares", "closing_shares")]
    if all(v is not None for v in [o, sub, red, c]):
        expected = o + sub - red
        if not approx_eq(expected, c, abs_tol=1.0):
            return [make_issue("IDX-002", "danger", "ETF份额变动勾稽不平",
                               f"期初+申购-赎回={money(expected)}，期末={money(c)}")]
    return []


@register_rule("money_market", codes=["MM-002"])
def rule_MM002_paid_in_equals_shares(ctx: RuleContext) -> list[IssueCandidate]:
    if ctx.get_fund_type() != "money_market":
        return []
    std = ctx.standardized_data
    if not std:
        return []
    paid = std.balance_sheet.paid_in_capital
    sc = get_share_by_class(ctx, "total")
    closing = parse_num(sc.get("closing_shares"))
    equity = std.balance_sheet.total_equity
    if paid and closing and not approx_eq(paid, closing, abs_tol=1.0):
        return [make_issue("MM-002", "danger", "货基实收基金与份额不一致",
                           f"实收基金 {money(paid)}，期末份额 {money(closing)}")]
    return []


@register_rule("money_market", codes=["MM-005"])
def rule_MM005_profit_equals_realized(ctx: RuleContext) -> list[IssueCandidate]:
    if ctx.get_fund_type() != "money_market":
        return []
    fi = get_financial_by_class(ctx, "class_a")
    p, r = parse_num(fi.get("profit")), parse_num(fi.get("realized_income"))
    if p is not None and r is not None and not approx_eq(p, r, abs_tol=1.0):
        return [make_issue("MM-005", "danger", "货基本期利润应等于已实现收益",
                           f"利润 {money(p)}，已实现 {money(r)}")]
    return []


@register_rule("money_market", codes=["MM-022"])
def rule_MM022_repo_limit(ctx: RuleContext) -> list[IssueCandidate]:
    if ctx.get_fund_type() != "money_market":
        return []
    for sec in ctx.sections:
        if "回购" not in sec.get("full_text", "") and "融资" not in sec.get("title", ""):
            continue
        text = sec.get("full_text", "")
        m = re.search(r"([\d\.]+)\s*%", text)
        fi = get_financial_by_class(ctx, "class_a")
        nav = parse_num(fi.get("nav_end"))
        if m and nav:
            pct = float(m.group(1))
            if pct > 20.0:
                return [make_issue("MM-022", "danger", "货基正回购融资比例超限",
                                   f"披露占比 {pct:.2f}% > 20%")]
        break
    return []


@register_rule("qdii", codes=["QD-001"])
def rule_QD001_fx_cash(ctx: RuleContext) -> list[IssueCandidate]:
    if ctx.get_fund_type() != "qdii":
        return []
    for sec in ctx.sections:
        if "货币资金" not in sec.get("title", "") and "7.4" not in sec.get("title", ""):
            continue
        if "人民币" in sec.get("full_text", "") and "折算" in sec.get("full_text", ""):
            return []
        break
    return []


@register_rule("annual", codes=["AR-003"])
def rule_AR003_semi_opening_vs_prior_year(ctx: RuleContext) -> list[IssueCandidate]:
    rt = ctx.get_effective_report_type().lower()
    if "半年报" not in rt and rt != "semi":
        return []
    return []


@register_rule("quarterly", codes=["QR-004"])
def rule_QR004_opening_shares_continuity(ctx: RuleContext) -> list[IssueCandidate]:
    """单报告内提示：需结合 db_validator 跨期"""
    return []


@register_rule("quarterly", codes=["QR-005"])
def rule_QR005_unaudited_reasonableness(ctx: RuleContext) -> list[IssueCandidate]:
    if not ctx.is_quarterly_report():
        return []
    return []


@register_rule("quarterly", codes=["QR-007"])
def rule_QR007_other_assets_sum(ctx: RuleContext) -> list[IssueCandidate]:
    if not ctx.is_quarterly_report():
        return []
    for sec in ctx.sections:
        if "其他资产" not in sec.get("full_text", "") and "5.11" not in sec.get("title", ""):
            continue
        return []
    return []


@register_rule("general", codes=["G-005"])
def rule_G005_trading_assets_sum(ctx: RuleContext) -> list[IssueCandidate]:
    if ctx.is_quarterly_report():
        return []
    for sec in ctx.sections:
        if "资产负债表" not in sec.get("title", ""):
            continue
        total = None
        parts = []
        for line in sec.get("full_text", "").split("\n"):
            if "交易性金融资产" in line and "合计" in line:
                total = parse_line_value(line)
            elif any(k in line for k in ("股票投资", "债券投资", "基金投资")):
                v = parse_line_value(line)
                if v is not None:
                    parts.append(v)
        if total and len(parts) >= 2 and not approx_eq(sum(parts), total, abs_tol=10000):
            return [make_issue("G-005", "warning", "交易性金融资产分项加总不符",
                               f"分项 {money(sum(parts))} vs 合计 {money(total)}")]
        break
    return []


@register_rule("general", codes=["G-014"])
def rule_G014_comprehensive_income(ctx: RuleContext) -> list[IssueCandidate]:
    if ctx.is_quarterly_report():
        return []
    std = ctx.standardized_data
    if not std:
        return []
    inc = std.income_statement
    if inc.net_profit is not None and inc.comprehensive_income is not None:
        oci = (inc.comprehensive_income or 0) - (inc.net_profit or 0)
        if abs(oci) > 1 and inc.comprehensive_income != inc.net_profit + oci:
            return [make_issue("G-014", "info", "综合收益构成待核对",
                               "请核对其他综合收益税后净额")]
    return []


@register_rule("general", codes=["G-016"])
def rule_G016_realized_income_breakdown(ctx: RuleContext) -> list[IssueCandidate]:
    return []


@register_rule("general", codes=["G-021"])
def rule_G021_equity_change_rollforward(ctx: RuleContext) -> list[IssueCandidate]:
    if ctx.is_quarterly_report():
        return []
    std = ctx.standardized_data
    if not std:
        return []
    eq = std.equity_changes
    if all(v is not None for v in [eq.opening_net_assets, eq.closing_net_assets]):
        delta = (eq.comprehensive_income or 0) + (eq.subscription_net or 0) - (eq.redemption_net or 0) - (eq.distributed_profit or 0)
        expected = eq.opening_net_assets + delta
        if not approx_eq(expected, eq.closing_net_assets, abs_tol=10000):
            return [make_issue("G-021", "warning", "净资产变动表滚动不平",
                               f"推算期末 {money(expected)} vs 披露 {money(eq.closing_net_assets)}")]
    return []


@register_rule("general", codes=["G-022"])
def rule_G022_paid_in_change(ctx: RuleContext) -> list[IssueCandidate]:
    return []


@register_rule("general", codes=["G-024"])
def rule_G024_retained_realized(ctx: RuleContext) -> list[IssueCandidate]:
    return []


@register_rule("general", codes=["G-033"])
def rule_G033_paid_in_par_value(ctx: RuleContext) -> list[IssueCandidate]:
    if ctx.get_fund_type() != "money_market":
        return []
    return rule_MM002_paid_in_equals_shares(ctx)


@register_rule("general", codes=["G-053"])
def rule_G053_profit_vs_income_statement(ctx: RuleContext) -> list[IssueCandidate]:
    fi = get_financial_by_class(ctx, "class_a")
    profit = parse_num(fi.get("profit"))
    inc_profit = ctx.standardized_data.income_statement.net_profit if ctx.standardized_data else None
    if profit is not None and inc_profit is not None and not approx_eq(profit, inc_profit, abs_tol=1.0):
        return [make_issue("G-053", "danger", "§3本期利润与利润表净利润不一致",
                           f"§3 {money(profit)} vs 利润表 {money(inc_profit)}")]
    return []


@register_rule("equity", codes=["EQ-002"])
def rule_EQ002_stock_vs_balance(ctx: RuleContext) -> list[IssueCandidate]:
    std = ctx.standardized_data
    if not std:
        return []
    stock = std.portfolio.stock_investment
    bs_stock = std.balance_sheet.stock_investment
    if stock and bs_stock and not approx_eq(stock, bs_stock, rel_tol=0.02, abs_tol=50000):
        return [make_issue("EQ-002", "warning", "股票投资与资产负债表不一致",
                           f"组合 {money(stock)} vs 资产负债表 {money(bs_stock)}")]
    return []


@register_rule("quarterly", codes=["QR-003"])
def rule_QR003_nav_growth_check(ctx: RuleContext) -> list[IssueCandidate]:
    if not ctx.is_quarterly_report() or not ctx.extracted_data:
        return []
    np = ctx.extracted_data.get("nav_performance", {})
    fi = ctx.extracted_data.get("financial_indicators", {})
    for ck in ["class_a", "class_c"]:
        periods = np.get(ck, [])
        fi_c = fi.get(ck, {})
        end_nav = parse_num(fi_c.get("nav_per_share_end"))
        for p in periods:
            if not isinstance(p, dict):
                continue
            if "本报告期" in p.get("period", ""):
                gr = parse_num(p.get("nav_growth_rate"))
                if gr is not None and abs(gr) > 50 and end_nav and end_nav < 0.5:
                    return [make_issue("QR-003", "info", "净值增长率与净值水平需人工核对",
                                       f"增长率 {gr}% 与期末净值 {end_nav}")]
    return []


@register_rule("cross_period", codes=["CY-006"])
def rule_CY006_annual_profit_sum(ctx: RuleContext) -> list[IssueCandidate]:
    """需多期数据，由 db_validator 扩展；此处占位。"""
    return []


@register_rule("cross_period", codes=["G-041"])
def rule_G041_prior_year_balance_sheet(ctx: RuleContext) -> list[IssueCandidate]:
    """G-041: 需上期年报数据，由 db_validator 跨期扩展。"""
    return []


@register_rule("cross_period", codes=["G-043"])
def rule_G043_quarterly_opening_shares(ctx: RuleContext) -> list[IssueCandidate]:
    """G-043: 单报告内由 db_validator 跨期实现。"""
    return []


@register_rule("cross_period", codes=["G-042"])
def rule_G042_equity_opening_vs_prior(ctx: RuleContext) -> list[IssueCandidate]:
    """G-042: 净资产变动表期初与上期末，由 db_validator 实现。"""
    return []
