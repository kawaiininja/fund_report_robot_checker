"""UFA 提取字段工具函数。

保留项（无 fund_extraction 依赖）：
- builtin_reconciliation_rules() — UFA bootstrap 规则（3 条内置钩稽公式）
- field_rows_for_persistence() — ExtractedField → DB 持久化行转换

已移除项（依赖 fund_extraction）：
- build_extracted_fields() — 降级路径专用，已随 fund_extraction 移除
- _share_change_fields() / _holder_fields() / _nav_fields() / _financial_statement_fields()
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from app.services.ufa.address import ExtractedField


def builtin_reconciliation_rules():
    """Deterministic rules expressed as AST formulas for Phase 2 bootstrap."""
    from app.services.ufa.reconciliation.models import ReconciliationRule

    return [
        ReconciliationRule(
            formula="SHARE_BEGIN + SHARE_SUB - SHARE_RED = SHARE_END",
            rule_sheet="当期勾稽",
            rule_no="SHARE-001",
            severity="danger",
        ),
        ReconciliationRule(
            formula="HOLDER_INST_RATIO + HOLDER_IND_RATIO = 100",
            rule_sheet="当期勾稽",
            rule_no="HOLDER-001",
            severity="warning",
        ),
        ReconciliationRule(
            formula="NAV_GROWTH - NAV_BENCHMARK = NAV_DIFF",
            rule_sheet="当期勾稽",
            rule_no="NAV-001",
            severity="warning",
        ),
    ]


def field_rows_for_persistence(fields: Iterable[ExtractedField]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for field in fields:
        rows.append({
            "category": field.table_name,
            "ufa_address": field.ufa,
            "label": field.item,
            "raw_value": field.raw_value,
            "source_table_index": field.source_table_index or None,
            "source_row": field.source_row or None,
            "source_col": field.source_col or None,
            "extra": {
                "table_name": field.table_name,
                "sub_table": field.sub_table,
                "project": field.item,
                "item": field.item,
                "period_label": field.period,
                "period": field.period,
                "share_label": field.share,
                "share": field.share,
                "column_name": field.column_name,
                "ufa": field.ufa,
            },
        })
    return rows


def _to_decimal(value: Any) -> Decimal | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text or text in {"-", "—", "N/A", "None", "null"}:
        return None
    text = (
        text.replace(",", "")
        .replace("，", "")
        .replace("%", "")
        .replace("元", "")
        .replace("份", "")
        .strip()
    )
    try:
        return Decimal(text)
    except (InvalidOperation, ValueError):
        return None
