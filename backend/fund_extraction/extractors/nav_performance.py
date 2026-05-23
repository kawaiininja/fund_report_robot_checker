from __future__ import annotations

from ..models import NavPerformanceRow
from ..normalize import clean_cell, extract_percent

NAV_TABLE_KEYWORDS = ["基金净值表现", "净值表现", "份额净值增长率"]


def extract_nav_performance(reader, meta: dict) -> list[NavPerformanceRow]:
    rows_out: list[NavPerformanceRow] = []
    base = {
        "fund_code": meta.get("fund_code", ""),
        "fund_name": meta.get("fund_name", ""),
        "report_date": meta.get("report_date", ""),
        "share_class": meta.get("share_class", "总"),
    }

    for table in reader.iter_tables():
        full = reader.table_full_text(table)
        if not any(k in full for k in NAV_TABLE_KEYWORDS):
            continue
        cells_rows = reader.table_rows_cells(table)
        if len(cells_rows) < 2:
            continue
        for row in cells_rows[1:]:
            if len(row) < 2:
                continue
            period = clean_cell(row[0])
            if not period or "阶段" in period or "期间" == period:
                continue
            if "过去" not in period and "个月" not in period and "年" not in period and "成立" not in period:
                if not any(extract_percent(c) for c in row[1:]):
                    continue
            vals = [extract_percent(c) or clean_cell(c) for c in row[1:]]
            while len(vals) < 6:
                vals.append("")
            rows_out.append(
                NavPerformanceRow(
                    **base,
                    period=period,
                    nav_growth_rate=vals[0] if len(vals) > 0 else "",
                    nav_growth_rate_std=vals[1] if len(vals) > 1 else "",
                    benchmark_return=vals[2] if len(vals) > 2 else "",
                    benchmark_return_std=vals[3] if len(vals) > 3 else "",
                    difference_1=vals[4] if len(vals) > 4 else "",
                    difference_2=vals[5] if len(vals) > 5 else "",
                )
            )
    return rows_out
