from __future__ import annotations

import re

from ..models import FinancialRow
from ..normalize import clean_cell, extract_amount, extract_percent

FINANCIAL_KEYWORDS = [
    ("realized_revenue", ["已实现收益", "本期已实现"]),
    ("profit", ["本期利润", "利润总额"]),
    ("weighted_avg_profit_per_share", ["加权平均", "份额利润"]),
    ("weighted_avg_return", ["加权平均", "利润率", "净值利润率"]),
    ("nav_growth_rate", ["净值增长率", "份额净值增长率"]),
    ("distributable_profit", ["可供分配", "利润"]),
    ("distributable_profit_per_share", ["可供分配", "份额利润"]),
    ("net_asset_value", ["资产净值", "期末基金资产净值"]),
    ("nav_per_share", ["份额净值", "期末基金份额净值"]),
]

TABLE_KEYWORDS = ["主要会计数据", "主要财务指标", "财务指标"]


def _match_indicator(row_text: str) -> tuple[str, str] | None:
    for field, kws in FINANCIAL_KEYWORDS:
        if all(k in row_text for k in kws):
            return field, row_text
    if "收益" in row_text and "已实现" in row_text:
        return "realized_revenue", row_text
    if "利润" in row_text and "加权" not in row_text and "可供" not in row_text:
        return "profit", row_text
    if "资产净值" in row_text:
        return "net_asset_value", row_text
    if "份额净值" in row_text and "增长率" not in row_text:
        return "nav_per_share", row_text
    if "增长率" in row_text:
        return "nav_growth_rate", row_text
    return None


def extract_financial_indicators(reader, meta: dict) -> list[FinancialRow]:
    rows_out: list[FinancialRow] = []
    base = {
        "fund_code": meta.get("fund_code", ""),
        "fund_name": meta.get("fund_name", ""),
        "report_date": meta.get("report_date", ""),
        "share_class": meta.get("share_class", "总"),
    }

    for table in reader.iter_tables():
        full = reader.table_full_text(table)
        if not any(k in full for k in TABLE_KEYWORDS):
            continue
        for row in reader.table_rows_cells(table):
            if len(row) < 2:
                continue
            label = clean_cell(row[0])
            matched = _match_indicator(label)
            if not matched:
                continue
            _, _ = matched
            amounts = []
            percents = []
            for cell in row[1:]:
                c = clean_cell(cell)
                if extract_percent(c):
                    percents.append(extract_percent(c))
                elif extract_amount(c) or re.search(r"\d", c):
                    amounts.append(extract_amount(c) or c)
            rows_out.append(
                FinancialRow(
                    **base,
                    indicator_name=label,
                    amounts=" | ".join(amounts),
                    percentages=" | ".join(percents),
                )
            )
    return rows_out
