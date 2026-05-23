from __future__ import annotations

from ..meta import should_skip_quarterly_for_expense_holder
from ..models import FundExpenseRow
from ..normalize import clean_cell, extract_amount

MGMT_KEY = "当期发生的基金应支付的管理费"
CUSTODY_KEY = "当期发生的基金应支付的托管费"


def extract_fund_expenses(reader, meta: dict) -> list[FundExpenseRow]:
    report_type = meta.get("report_type", "")
    if should_skip_quarterly_for_expense_holder(report_type):
        return []

    rows_out: list[FundExpenseRow] = []
    base = {
        "fund_code": meta.get("fund_code", ""),
        "fund_name": meta.get("fund_name", ""),
        "report_date": meta.get("report_date", ""),
        "share_class": meta.get("share_class", "总"),
        "report_type": report_type,
    }

    for table in reader.iter_tables():
        full = reader.table_full_text(table)
        expense_type = ""
        if MGMT_KEY in full:
            expense_type = "管理费"
        elif CUSTODY_KEY in full:
            expense_type = "托管费"
        else:
            continue

        period_text = ""
        cells_rows = reader.table_rows_cells(table)
        for row in cells_rows:
            if not row:
                continue
            joined = " ".join(row)
            if "本期" in joined or "上年度" in joined or "年" in joined and "月" in joined:
                for cell in row[1:]:
                    if "年" in cell and "月" in cell:
                        period_text = clean_cell(cell)
                        break
            first = clean_cell(row[0])
            if expense_type == "管理费" and MGMT_KEY in first:
                amount = extract_amount(row[1]) if len(row) > 1 else ""
                amount_prev = extract_amount(row[2]) if len(row) > 2 else ""
                rows_out.append(
                    FundExpenseRow(
                        **base,
                        expense_type=expense_type,
                        amount=amount,
                        amount_prev=amount_prev,
                        period=period_text,
                    )
                )
            elif expense_type == "托管费" and CUSTODY_KEY in first:
                amount = extract_amount(row[1]) if len(row) > 1 else ""
                amount_prev = extract_amount(row[2]) if len(row) > 2 else ""
                if not period_text and len(row) > 1 and "年" in row[1]:
                    period_text = clean_cell(row[1])
                rows_out.append(
                    FundExpenseRow(
                        **base,
                        expense_type=expense_type,
                        amount=amount,
                        amount_prev=amount_prev,
                        period=period_text,
                    )
                )

    return rows_out
