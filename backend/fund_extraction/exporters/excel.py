"""Excel 导出 — docs §6.1"""

from __future__ import annotations

from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from ..models import DocumentExtractionResult

HEADER_FILL = PatternFill(start_color="CCE5FF", end_color="CCE5FF", fill_type="solid")
HEADER_FONT = Font(bold=True)
HEADER_ALIGN = Alignment(horizontal="center")


def _write_sheet(ws, headers: list[str], rows: list[list]):
    ws.append(headers)
    for cell in ws[1]:
        cell.font = HEADER_FONT
        cell.fill = HEADER_FILL
        cell.alignment = HEADER_ALIGN
    for row in rows:
        ws.append(row)
        for cell in ws[ws.max_row]:
            cell.alignment = Alignment(horizontal="left")
    for col in ws.columns:
        max_len = 0
        col_letter = col[0].column_letter
        for cell in col:
            if cell.value:
                max_len = max(max_len, min(len(str(cell.value)), 50))
        ws.column_dimensions[col_letter].width = max(12, max_len + 2)


def save_to_excel(documents: list[DocumentExtractionResult], output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    wb = Workbook()
    wb.remove(wb.active)

    basic_rows = []
    fin_rows = []
    nav_rows = []
    port_rows = []
    share_rows = []
    expense_rows = []
    holder_rows = []

    for doc in documents:
        if doc.basic_info:
            b = doc.basic_info.to_dict()
            basic_rows.append(
                [
                    b["file_path"],
                    b["file_name"],
                    b["fund_code"],
                    b["fund_name"],
                    b["report_date"],
                    b["fund_type"],
                    b["share_class"],
                    b["report_type"],
                ]
            )
        for r in doc.financial_indicators:
            d = r.to_dict()
            fin_rows.append(
                [
                    d["fund_code"],
                    d["fund_name"],
                    d["report_date"],
                    d["share_class"],
                    d["indicator_name"],
                    d["amounts"],
                    d["percentages"],
                ]
            )
        for r in doc.nav_performance:
            d = r.to_dict()
            nav_rows.append(
                [
                    d["fund_code"],
                    d["fund_name"],
                    d["report_date"],
                    d["share_class"],
                    d["period"],
                    d["nav_growth_rate"],
                    d["nav_growth_rate_std"],
                    d["benchmark_return"],
                    d["benchmark_return_std"],
                    d["difference_1"],
                    d["difference_2"],
                ]
            )
        for r in doc.portfolio:
            d = r.to_dict()
            port_rows.append(
                [
                    d["fund_code"],
                    d["fund_name"],
                    d["report_date"],
                    d["share_class"],
                    d["table_index"],
                    d["item"],
                    d["amount"],
                    d["percentage"],
                ]
            )
        for r in doc.share_changes:
            d = r.to_dict()
            share_rows.append(
                [
                    d["fund_code"],
                    d["fund_name"],
                    d["report_date"],
                    d["share_class"],
                    d["begin_share"],
                    d["end_share"],
                    d["subscription_share"],
                    d["redemption_share"],
                    d["change_amount"],
                ]
            )
        for r in doc.fund_expenses:
            d = r.to_dict()
            expense_rows.append(
                [
                    d["fund_code"],
                    d["fund_name"],
                    d["report_date"],
                    d["share_class"],
                    d["report_type"],
                    d["expense_type"],
                    d["amount"],
                    d["amount_prev"],
                    d["period"],
                ]
            )
        for r in doc.holder_info:
            d = r.to_dict()
            holder_rows.append(
                [
                    d["fund_code"],
                    d["fund_name"],
                    d["report_date"],
                    d["share_class"],
                    d["holder_count"],
                    d["avg_share_per_holder"],
                    d["institution_share"],
                    d["institution_ratio"],
                    d["individual_share"],
                    d["individual_ratio"],
                ]
            )

    sheets = [
        ("基金基本情况", ["file_path", "file_name", "fund_code", "fund_name", "report_date", "fund_type", "share_class", "report_type"], basic_rows),
        ("主要财务指标", ["fund_code", "fund_name", "report_date", "share_class", "indicator_name", "amounts", "percentages"], fin_rows),
        ("基金净值表现", ["fund_code", "fund_name", "report_date", "share_class", "period", "nav_growth_rate", "nav_growth_rate_std", "benchmark_return", "benchmark_return_std", "difference_1", "difference_2"], nav_rows),
        ("投资组合", ["fund_code", "fund_name", "report_date", "share_class", "table_index", "item", "amount", "percentage"], port_rows),
        ("份额变动", ["fund_code", "fund_name", "report_date", "share_class", "begin_share", "end_share", "subscription_share", "redemption_share", "change_amount"], share_rows),
        ("基金费用", ["fund_code", "fund_name", "report_date", "share_class", "report_type", "expense_type", "amount", "amount_prev", "period"], expense_rows),
        ("基金份额持有人户数", ["fund_code", "fund_name", "report_date", "share_class", "holder_count", "avg_share_per_holder", "institution_share", "institution_ratio", "individual_share", "individual_ratio"], holder_rows),
    ]

    for title, headers, rows in sheets:
        ws = wb.create_sheet(title)
        _write_sheet(ws, headers, rows)

    wb.save(path)
    return path
