from __future__ import annotations

from ..models import ShareChangeRow
from ..normalize import clean_cell, extract_amount

SHARE_TABLE_KEYWORDS = [
    ("single", ["基金份额总额"]),
    ("pair_begin_end", ["期初", "期末"]),
    ("pair_sub_red", ["总申购", "总赎回"]),
]


def _table_matches_share(full_text: str) -> bool:
    if "基金份额的变动" in full_text or "份额变动" in full_text:
        return True
    for _, kws in SHARE_TABLE_KEYWORDS:
        if all(k in full_text for k in kws):
            return True
    if "基金份额总额" in full_text:
        return True
    return False


def _parse_share_row(cells: list[str]) -> dict[str, str]:
    if len(cells) < 2:
        return {}
    first = clean_cell(cells[0])
    value = extract_amount(cells[1]) or clean_cell(cells[1])
    out: dict[str, str] = {}

    if "期初" in first and "基金份额" in first:
        out["begin_share"] = value
    elif "期末" in first and ("基金份额" in first or "份额总额" in first):
        out["end_share"] = value
    elif "总申购" in first or "申购份额" in first or "期间基金总申购" in first:
        out["subscription_share"] = value
    elif "总赎回" in first or "赎回份额" in first or "期间基金总赎回" in first:
        out["redemption_share"] = value
    elif "基金份额总额" in first and "合同生效" not in first and "报告期" not in first:
        if not out.get("end_share"):
            out["end_share"] = value
    elif "变动" in first and "份额" in first:
        out["change_amount"] = value
    return out


def extract_share_changes(reader, meta: dict) -> list[ShareChangeRow]:
    merged: dict[str, str] = {}
    base = {
        "fund_code": meta.get("fund_code", ""),
        "fund_name": meta.get("fund_name", ""),
        "report_date": meta.get("report_date", ""),
        "share_class": meta.get("share_class", "总"),
    }

    for table in reader.iter_tables():
        full = reader.table_full_text(table)
        if not _table_matches_share(full):
            continue
        for row in reader.table_rows_cells(table):
            parsed = _parse_share_row(row)
            for k, v in parsed.items():
                if v:
                    merged[k] = v

    if not merged:
        return []

    return [
        ShareChangeRow(
            **base,
            begin_share=merged.get("begin_share", ""),
            end_share=merged.get("end_share", ""),
            subscription_share=merged.get("subscription_share", ""),
            redemption_share=merged.get("redemption_share", ""),
            change_amount=merged.get("change_amount", ""),
        )
    ]
