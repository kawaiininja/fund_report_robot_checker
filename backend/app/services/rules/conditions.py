"""规则执行前置条件。"""

from __future__ import annotations

from app.services.rule_models import RuleContext

QUARTERLY_TYPES = ("q1", "q2", "q3", "q4", "季报")
ANNUAL_SEMI_TYPES = ("annual", "semi", "年报", "半年报", "中报")


def is_quarterly_report(ctx: RuleContext) -> bool:
    rt = ctx.get_effective_report_type().lower()
    return "季报" in rt or rt in QUARTERLY_TYPES


def is_annual_or_semi(ctx: RuleContext) -> bool:
    rt = ctx.get_effective_report_type().lower()
    return any(x in rt for x in ("年报", "半年报", "中报")) or rt in ("annual", "semi")


def has_section(ctx: RuleContext, *keywords: str) -> bool:
    for sec in ctx.sections:
        title = sec.get("title", "")
        if any(kw in title for kw in keywords):
            return True
    return False


def has_extracted_data(ctx: RuleContext) -> bool:
    return bool(ctx.extracted_data or ctx.standardized_data)


def applies_fund_type(ctx: RuleContext, *types: str) -> bool:
    return ctx.get_fund_type() in types


def missing_fields(ctx: RuleContext, *fields: str) -> list[str]:
    """检查 standardized balance_sheet 等扩展字段是否缺失。"""
    missing: list[str] = []
    std = ctx.report_data
    if not std:
        return list(fields)
    for f in fields:
        parts = f.split(".")
        obj = std
        for p in parts:
            if obj is None:
                missing.append(f)
                break
            if hasattr(obj, p):
                obj = getattr(obj, p)
            elif isinstance(obj, dict):
                obj = obj.get(p)
            else:
                missing.append(f)
                break
        else:
            if obj is None:
                missing.append(f)
    return missing
