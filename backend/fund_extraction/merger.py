"""双通道合并。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import (
    BasicInfo,
    DocumentExtractionResult,
    FinancialRow,
    FundExpenseRow,
    HolderInfoRow,
    NavPerformanceRow,
    PortfolioRow,
    ShareChangeRow,
)
from .normalize import values_equal


def _pick_field(rule_val: str, llm_val: str, *, numeric: bool = False) -> tuple[str, str, bool]:
    """返回 (canonical, source_tag, conflict)"""
    r, l = rule_val or "", llm_val or ""
    if r and l:
        if values_equal(r, l, numeric=numeric):
            return r, "agreed", False
        return r, "rule_conflict", True
    if r:
        return r, "rule", False
    if l:
        return l, "llm_only", False
    return "", "empty", False


def merge_basic(rule: BasicInfo | None, llm: BasicInfo | None) -> tuple[BasicInfo | None, list[dict]]:
    conflicts = []
    if not rule and not llm:
        return None, conflicts
    r = rule.to_dict() if rule else {}
    l = llm.to_dict() if llm else {}
    out = {}
    for key in BasicInfo.__dataclass_fields__:
        if key in ("file_path", "file_name"):
            out[key] = r.get(key) or l.get(key) or ""
            continue
        cv, src, conflict = _pick_field(r.get(key, ""), l.get(key, ""))
        out[key] = cv
        if conflict:
            conflicts.append({"category": "basic_info", "field": key, "rule": r.get(key), "llm": l.get(key)})
    return BasicInfo(**out), conflicts


def merge_documents(
    rule_doc: DocumentExtractionResult | None,
    llm_doc: DocumentExtractionResult | None,
) -> tuple[DocumentExtractionResult, list[dict]]:
    conflicts: list[dict] = []
    fp = (rule_doc or llm_doc).file_path if (rule_doc or llm_doc) else ""

    if rule_doc and not llm_doc:
        merged = DocumentExtractionResult(
            file_path=fp,
            source="merged",
            basic_info=rule_doc.basic_info,
            financial_indicators=rule_doc.financial_indicators,
            nav_performance=rule_doc.nav_performance,
            portfolio=rule_doc.portfolio,
            share_changes=rule_doc.share_changes,
            fund_expenses=rule_doc.fund_expenses,
            holder_info=rule_doc.holder_info,
            errors=list(rule_doc.errors),
        )
        return merged, conflicts

    if llm_doc and not rule_doc:
        merged = DocumentExtractionResult(
            file_path=fp,
            source="merged",
            basic_info=llm_doc.basic_info,
            financial_indicators=llm_doc.financial_indicators,
            nav_performance=llm_doc.nav_performance,
            portfolio=llm_doc.portfolio,
            share_changes=llm_doc.share_changes,
            fund_expenses=llm_doc.fund_expenses,
            holder_info=llm_doc.holder_info,
            errors=list(llm_doc.errors),
        )
        return merged, conflicts

    basic, c0 = merge_basic(rule_doc.basic_info, llm_doc.basic_info)
    conflicts.extend(c0)

    # 列表类：规则优先，LLM 仅补充空表；份额/费用/持有人以规则为准
    merged = DocumentExtractionResult(
        file_path=fp,
        source="merged",
        basic_info=basic,
        financial_indicators=rule_doc.financial_indicators or llm_doc.financial_indicators,
        nav_performance=rule_doc.nav_performance or llm_doc.nav_performance,
        portfolio=rule_doc.portfolio or llm_doc.portfolio,
        share_changes=_merge_share_rows(rule_doc.share_changes, llm_doc.share_changes, conflicts, fp),
        fund_expenses=rule_doc.fund_expenses or llm_doc.fund_expenses,
        holder_info=rule_doc.holder_info or llm_doc.holder_info,
        errors=list(rule_doc.errors) + list(llm_doc.errors),
    )
    return merged, conflicts


def _merge_share_rows(
    rule_rows: list[ShareChangeRow],
    llm_rows: list[ShareChangeRow],
    conflicts: list[dict],
    file_path: str,
) -> list[ShareChangeRow]:
    if not rule_rows and not llm_rows:
        return []
    if not rule_rows:
        return llm_rows
    if not llm_rows:
        return rule_rows

    r = rule_rows[0]
    l = llm_rows[0]
    out = ShareChangeRow(
        fund_code=r.fund_code or l.fund_code,
        fund_name=r.fund_name or l.fund_name,
        report_date=r.report_date or l.report_date,
        share_class=r.share_class or l.share_class,
    )
    for field in ("begin_share", "end_share", "subscription_share", "redemption_share", "change_amount"):
        rv = getattr(r, field)
        lv = getattr(l, field)
        cv, _, conflict = _pick_field(rv, lv, numeric=True)
        setattr(out, field, cv)
        if conflict:
            conflicts.append({
                "file_path": file_path,
                "category": "share_changes",
                "field": field,
                "rule": rv,
                "llm": lv,
            })
    return [out]


def write_conflicts(path: Path, conflicts: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as f:
        for c in conflicts:
            f.write(json.dumps(c, ensure_ascii=False) + "\n")
