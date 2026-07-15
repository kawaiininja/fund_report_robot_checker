"""UFA 提取字段工具函数。

保留项（无 fund_extraction 依赖）：
- builtin_reconciliation_rules() — 内置兜底规则（已移除抽象代码规则，当前为空）
- field_rows_for_persistence() — ExtractedField → DB 持久化行转换

已移除项：
- UFA-SHARE-001 / UFA-HOLDER-001 / UFA-NAV-001 — 抽象代码关键词匹配机制存在多份额/多时段匹配混乱缺陷，已由 DB 存储的显式 UFA 地址规则替代
- build_extracted_fields() — 降级路径专用，已随 fund_extraction 移除
- _share_change_fields() / _holder_fields() / _nav_fields() / _financial_statement_fields()
"""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from app.services.ufa.address import ExtractedField
from fund_extractor.reconciliation.formula_semantics import is_code_field_text


def builtin_reconciliation_rules():
    """返回内置兜底勾稽规则列表（当前为空）。

    历史上包含 UFA-SHARE-001、UFA-HOLDER-001、UFA-NAV-001 三条抽象代码规则，
    已于 2026-07 移除。这些规则由 DB 存储的显式 UFA 地址规则替代。
    保留此函数以维持 UFARulesManager 的降级路径兼容性。
    """
    return []


def field_rows_for_persistence(fields: Iterable[ExtractedField]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for field in fields:
        is_code = is_code_field_text(field.item, field.column_name, field.ufa)
        rows.append({
            "category": field.table_name,
            "ufa_address": field.ufa,
            "label": field.item,
            "raw_value": field.raw_value,
            # Codes keep numeric_value=None so leading zeros survive in raw_value only.
            "numeric_value": None if is_code else field.numeric_value,
            "is_code_field": is_code,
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
                "value_type": "code" if is_code else "numeric",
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
