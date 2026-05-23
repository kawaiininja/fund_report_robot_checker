from __future__ import annotations

import re

from ..models import PortfolioRow
from ..normalize import clean_cell, extract_amount, extract_percent

PORTFOLIO_KEYWORDS = [
    "投资组合",
    "资产组合",
    "行业类别",
    "债券品种",
    "股票投资组合",
    "按行业",
    "按债券",
    "剩余期限",
]


def extract_portfolio(reader, meta: dict) -> list[PortfolioRow]:
    rows_out: list[PortfolioRow] = []
    base = {
        "fund_code": meta.get("fund_code", ""),
        "fund_name": meta.get("fund_name", ""),
        "report_date": meta.get("report_date", ""),
        "share_class": meta.get("share_class", "总"),
    }

    for table_idx, table in enumerate(reader.iter_tables()):
        full = reader.table_full_text(table)
        if not any(k in full for k in PORTFOLIO_KEYWORDS):
            continue
        if "管理费" in full or "托管费" in full or "持有人户数" in full:
            continue
        for row in reader.table_rows_cells(table):
            if len(row) < 3:
                continue
            item = clean_cell(row[-3] if len(row) >= 3 else row[0])
            if not item or item in ("项目", "序号", "行业类别", "债券品种"):
                continue
            if "合计" in item and "行业" not in full and "品种" not in full:
                pass
            amount = ""
            pct = ""
            for cell in reversed(row):
                c = clean_cell(cell)
                if extract_percent(c) and not pct:
                    pct = extract_percent(c)
                elif (extract_amount(c) or _has_digit(c)) and not amount:
                    amount = extract_amount(c) or c
            if amount or pct:
                rows_out.append(
                    PortfolioRow(
                        **base,
                        table_index=table_idx,
                        item=item,
                        amount=amount,
                        percentage=pct,
                    )
                )
    return rows_out


def _has_digit(c: str) -> bool:
    return bool(re.search(r"\d", c))
