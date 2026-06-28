"""Build canonical UFA ExtractedField rows from Phase 1 extraction output."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from typing import Any, Iterable

from fund_extraction.models import DocumentExtractionResult

from app.services.ufa.address import ExtractedField

TABLE_SHARE = "7.2 基金份额变动情况"
TABLE_HOLDER = "9.2 期末基金份额持有人户数及持有人结构"
TABLE_NAV = "3.2 基金净值表现"


def build_extracted_fields(extraction: DocumentExtractionResult) -> list[ExtractedField]:
    fields: list[ExtractedField] = []
    fields.extend(_share_change_fields(extraction))
    fields.extend(_holder_fields(extraction))
    fields.extend(_nav_fields(extraction))
    return fields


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


def _share_change_fields(extraction: DocumentExtractionResult) -> list[ExtractedField]:
    fields: list[ExtractedField] = []
    for idx, row in enumerate(extraction.share_changes, start=1):
        mapping = {
            "SHARE_BEGIN": ("报告期期初基金份额总额", row.begin_share),
            "SHARE_SUB": ("期间基金总申购份额", row.subscription_share),
            "SHARE_RED": ("期间基金总赎回份额", row.redemption_share),
            "SHARE_END": ("报告期期末基金份额总额", row.end_share),
        }
        for ufa_key, (item, raw_value) in mapping.items():
            numeric = _to_decimal(raw_value)
            if numeric is None and not raw_value:
                continue
            fields.append(ExtractedField(
                table_name=TABLE_SHARE,
                item=item,
                period="本年度",
                raw_value=str(raw_value or ""),
                numeric_value=numeric,
                ufa=ufa_key,
            ))
    return fields


def _holder_fields(extraction: DocumentExtractionResult) -> list[ExtractedField]:
    fields: list[ExtractedField] = []
    for row in extraction.holder_info:
        mapping = {
            "HOLDER_INST_RATIO": ("机构投资者持有比例", row.institution_ratio),
            "HOLDER_IND_RATIO": ("个人投资者持有比例", row.individual_ratio),
        }
        for ufa_key, (item, raw_value) in mapping.items():
            numeric = _to_decimal(raw_value)
            if numeric is None:
                continue
            fields.append(ExtractedField(
                table_name=TABLE_HOLDER,
                item=item,
                period="本年度",
                raw_value=str(raw_value or ""),
                numeric_value=numeric,
                ufa=ufa_key,
            ))
    return fields


def _nav_fields(extraction: DocumentExtractionResult) -> list[ExtractedField]:
    fields: list[ExtractedField] = []
    for row in extraction.nav_performance:
        mapping = {
            "NAV_GROWTH": ("净值增长率", row.nav_growth_rate),
            "NAV_BENCHMARK": ("业绩比较基准收益率", row.benchmark_return),
            "NAV_DIFF": ("净值增长率减业绩比较基准收益率", row.difference_1),
        }
        for ufa_key, (item, raw_value) in mapping.items():
            numeric = _to_decimal(raw_value)
            if numeric is None:
                continue
            fields.append(ExtractedField(
                table_name=TABLE_NAV,
                item=item,
                period=row.period or "本年度",
                raw_value=str(raw_value or ""),
                numeric_value=numeric,
                ufa=ufa_key,
            ))
    return fields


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
