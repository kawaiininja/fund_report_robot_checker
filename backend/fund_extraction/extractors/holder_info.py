from __future__ import annotations

import re

from ..meta import should_skip_quarterly_for_expense_holder
from ..models import HolderInfoRow
from ..normalize import clean_cell, is_header_cell, is_pure_holder_count

HOLDER_KEYWORDS = ["持有人户数", "户均持有"]


def _holder_table_match(full_text: str) -> bool:
    return any(k in full_text for k in HOLDER_KEYWORDS)


def parse_data_row(cells: list[str]) -> dict[str, str] | None:
    c = [clean_cell(x) for x in cells]
    if not c or not any(c):
        return None
    if is_pure_holder_count(c[0]) and len(c) >= 6:
        return {
            "holder_count": c[0].replace(",", ""),
            "avg_share_per_holder": c[1],
            "institution_share": c[2],
            "institution_ratio": c[3],
            "individual_share": c[4],
            "individual_ratio": c[5],
        }
    if len(c) >= 7 and not re.match(r"^\d", c[0]):
        return {
            "holder_count": c[1].replace(",", ""),
            "avg_share_per_holder": c[2],
            "institution_share": c[3],
            "institution_ratio": c[4],
            "individual_share": c[5],
            "individual_ratio": c[6],
        }
    if c[0] == "" and len(c) >= 6 and is_pure_holder_count(c[0] if c[0] else c[1]):
        idx = 1 if not c[0] else 0
        if is_pure_holder_count(c[idx]):
            return {
                "holder_count": c[idx].replace(",", ""),
                "avg_share_per_holder": c[idx + 1] if len(c) > idx + 1 else "",
                "institution_share": c[idx + 2] if len(c) > idx + 2 else "",
                "institution_ratio": c[idx + 3] if len(c) > idx + 3 else "",
                "individual_share": c[idx + 4] if len(c) > idx + 4 else "",
                "individual_ratio": c[idx + 5] if len(c) > idx + 5 else "",
            }
    if len(c) >= 6 and re.match(r"^\d{1,3}(?:,\d{3})*$", c[0].replace(" ", "")):
        return {
            "holder_count": c[0].replace(",", ""),
            "avg_share_per_holder": c[1],
            "institution_share": c[2],
            "institution_ratio": c[3],
            "individual_share": c[4],
            "individual_ratio": c[5],
        }
    return None


def try_extract_from_table(table) -> dict[str, str] | None:
    total_row = None
    first_data_row = None

    for row in table.rows:
        cells = [clean_cell(cell.text) for cell in row.cells]
        if not cells:
            continue
        first_text = cells[0]

        if "合计" in first_text:
            parsed = parse_data_row(cells)
            if parsed:
                total_row = parsed
            continue

        if is_header_cell(first_text):
            if first_text == "" and len(cells) > 1:
                parsed = parse_data_row(cells)
                if parsed:
                    first_data_row = first_data_row or parsed
            continue

        parsed = parse_data_row(cells)
        if parsed:
            first_data_row = first_data_row or parsed

    return total_row if total_row else first_data_row


def extract_holder_info(reader, meta: dict) -> list[HolderInfoRow]:
    report_type = meta.get("report_type", "")
    if should_skip_quarterly_for_expense_holder(report_type):
        return []

    base = {
        "fund_code": meta.get("fund_code", ""),
        "fund_name": meta.get("fund_name", ""),
        "report_date": meta.get("report_date", ""),
        "share_class": meta.get("share_class", "总"),
    }

    native_tables = reader.get_docx_tables_native()
    for table_idx, table in enumerate(native_tables):
        full_parts = []
        for row in table.rows:
            full_parts.extend(clean_cell(c.text) for c in row.cells)
        full_text = " ".join(full_parts)
        if not _holder_table_match(full_text):
            continue

        parsed = try_extract_from_table(table)
        if not parsed and table_idx + 1 < len(native_tables):
            next_table = native_tables[table_idx + 1]
            next_parts = []
            for row in next_table.rows:
                next_parts.extend(clean_cell(c.text) for c in row.cells)
            next_full = " ".join(next_parts)
            if not _holder_table_match(next_full):
                parsed = try_extract_from_table(next_table)

        if parsed:
            return [HolderInfoRow(**base, **parsed)]

    return []
