"""账务 Excel 读取工具 — 移植自源 app_web_v4.py。"""

from __future__ import annotations

import os
import re

import xlrd
from openpyxl import Workbook, load_workbook


def merge_balance_sheet_rows(xlrd_wb):
    """资产负债表.xls文件左右两栏拼接：D/E/F列从第6行（索引5）开始拼到A/B/C列下方"""
    ws = xlrd_wb.sheet_by_index(0)
    ncols = ws.ncols
    nrows = ws.nrows

    merged_rows = []
    for r in range(nrows):
        left_row = [ws.cell_value(r, c) if c < ncols else '' for c in range(3)]
        merged_rows.append(left_row)

    for r in range(5, nrows):
        right_row = [ws.cell_value(r, c + 3) if (c + 3) < ncols else '' for c in range(3)]
        if any(str(v).strip() for v in right_row):
            merged_rows.append(right_row)

    return merged_rows


import operator as _op

_EXCEL_OP_MAP = {'+': _op.add, '-': _op.sub, '*': _op.mul, '/': _op.truediv}


def eval_excel_formula(formula, ws):
    """计算简单Excel公式（支持 +、-、*、/ 和单元格引用，如 =C4/C16*100）"""
    expr = formula.lstrip('=').strip()
    tokens = re.split(r'([+\-*/])', expr)
    if len(tokens) < 2:
        return None
    try:
        def resolve_token(tok):
            tok = tok.strip()
            m = re.match(r'^([A-Z]+)(\d+)$', tok)
            if m:
                from openpyxl.utils import column_index_from_string
                col = column_index_from_string(m.group(1))
                row = int(m.group(2))
                val = ws.cell(row=row, column=col).value
                if val is None:
                    return 0
                if isinstance(val, str) and val.startswith('='):
                    return eval_excel_formula(val, ws) or 0
                return float(val)
            return float(tok)

        result = resolve_token(tokens[0])
        i = 1
        while i < len(tokens):
            op_str = tokens[i].strip()
            if op_str not in _EXCEL_OP_MAP:
                return None
            next_val = resolve_token(tokens[i + 1])
            result = _EXCEL_OP_MAP[op_str](result, next_val)
            i += 2
        return result
    except Exception:
        return None


def open_account_workbook(file_path):
    """打开账务 Excel，返回 (值模式 workbook, 公式模式 workbook|None)。

    - .xls：xlrd 读取后转 openpyxl；文件名含"资产负债表"时做左右栏拼接；
      无公式回退（返回的第二个值为 None）。
    - .xlsx：openpyxl 双加载（data_only=True / False），用于公式单元格回退。
    """
    basename = os.path.basename(file_path)
    is_balance_sheet = '资产负债表' in basename
    is_xls = file_path.lower().endswith('.xls') and not file_path.lower().endswith('.xlsx')

    if is_xls:
        xlrd_wb = xlrd.open_workbook(file_path)
        if is_balance_sheet:
            merged_rows = merge_balance_sheet_rows(xlrd_wb)
            wb = Workbook()
            wb.remove(wb.active)
            ws_new = wb.create_sheet(title='Sheet1')
            for row_data in merged_rows:
                ws_new.append(row_data)
        else:
            wb = Workbook()
            wb.remove(wb.active)
            for si in range(xlrd_wb.nsheets):
                xlrd_ws = xlrd_wb.sheet_by_index(si)
                ws_new = wb.create_sheet(title=xlrd_ws.name)
                for r in range(xlrd_ws.nrows):
                    row_data = [xlrd_ws.cell_value(r, c) for c in range(xlrd_ws.ncols)]
                    ws_new.append(row_data)
        return wb, None

    wb = load_workbook(file_path, read_only=True, data_only=True)
    try:
        wb_formula = load_workbook(file_path, read_only=True, data_only=False)
    except Exception:
        wb_formula = None
    return wb, wb_formula
