"""规则引擎共享工具函数。"""

from __future__ import annotations

import re
from typing import Any

from app.services.rule_models import IssueCandidate, RuleContext


def parse_num(value: Any) -> float | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if s in ("-", "—", "N/A", "null", "None", ""):
        return None
    s = s.replace(",", "").replace("，", "").replace("%", "")
    try:
        return float(s)
    except ValueError:
        return None


def approx_eq(a: float, b: float, rel_tol: float = 0.001, abs_tol: float = 1.0) -> bool:
    if a == 0 and b == 0:
        return True
    return abs(a - b) <= max(abs(b) * rel_tol, abs_tol)


def pct(value: float) -> str:
    return f"{value:.2f}%"


def money(value: float) -> str:
    if abs(value) >= 1e8:
        return f"{value/1e8:,.4f}亿"
    if abs(value) >= 1e4:
        return f"{value/1e4:,.4f}万"
    return f"{value:,.2f}"


def class_label(class_key: str) -> str:
    return class_key.replace("_", "/").upper()


def make_issue(
    rule_code: str,
    severity: str,
    title: str,
    description: str,
    *,
    section_id: str = "",
) -> IssueCandidate:
    return IssueCandidate(
        rule_code=rule_code,
        severity=severity,
        section_id=section_id,
        title=title,
        description=description,
    )


def parse_line_value(line: str) -> float | None:
    nums = re.findall(r"([\-\d,]+(?:\.\d+)?)", line)
    if not nums:
        return None
    try:
        return float(nums[-1].replace(",", ""))
    except ValueError:
        return None


def parse_line_value_first(line: str) -> float | None:
    """取行内首个数值（本期末/本年度），与 parse_line_value（取末位=上年度末）相对。
    资产负债表/净资产变动表通常本期末在前、上年度末在后，取首位能得本期数据。"""
    nums = re.findall(r"([\-\d,]+(?:\.\d+)?)", line)
    if not nums:
        return None
    try:
        return float(nums[0].replace(",", ""))
    except ValueError:
        return None


def extract_balance_sheet_totals(text: str) -> dict[str, float | None]:
    """提取资产负债表关键合计数。

    资产负债表"X 合计"行通常含两列：本期末 + 上年度末。本函数返回本期末值，
    与原"取最后一列（上年度末）"行为不同 — 多源比对 G-023 等业务需要的是本期末。
    """
    total_assets = total_liabilities = total_equity = None
    for line in text.split("\n"):
        if "资产总计" in line and "负债" not in line:
            total_assets = parse_line_value_first(line)
        elif "负债合计" in line:
            total_liabilities = parse_line_value_first(line)
        elif "净资产合计" in line or "所有者权益合计" in line:
            total_equity = parse_line_value_first(line)
    return {
        "total_assets": total_assets,
        "total_liabilities": total_liabilities,
        "total_equity": total_equity,
    }


def get_financial_by_class(ctx: RuleContext, class_key: str = "class_a") -> dict:
    if ctx.standardized_data:
        fi = ctx.standardized_data.financial_indicators.get(class_key)
        if fi:
            return fi.model_dump()
    if ctx.extracted_data:
        return (ctx.extracted_data.get("financial_indicators") or {}).get(class_key) or {}
    return {}


def get_share_by_class(ctx: RuleContext, class_key: str) -> dict:
    if ctx.standardized_data:
        sc = ctx.standardized_data.share_changes.get(class_key)
        if sc:
            return sc.model_dump()
    if ctx.extracted_data:
        return (ctx.extracted_data.get("share_changes") or {}).get(class_key) or {}
    return {}
