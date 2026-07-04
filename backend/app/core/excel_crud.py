"""
Excel 文件读写公共工具
- 支持 sheet 级别的行 CRUD 操作
- 直接读写物理文件，保证数据持久化
"""

import logging
from pathlib import Path
from typing import Any

import openpyxl
from fastapi import HTTPException, UploadFile

logger = logging.getLogger(__name__)


def read_sheet_data(ws) -> dict[str, Any]:
    """读取单个 sheet 全量数据，过滤空表头列"""
    rows = list(ws.iter_rows(values_only=True))
    if not rows:
        return {"headers": [], "rows": [], "total": 0}

    raw_headers = [str(c).strip() if c is not None else "" for c in rows[0]]
    valid_indices = [i for i, h in enumerate(raw_headers) if h]
    headers = [raw_headers[i] for i in valid_indices]

    data_rows = []
    for row in rows[1:]:
        if all(c is None or str(c).strip() == "" for c in row):
            continue
        record = {}
        for idx, i in enumerate(valid_indices):
            cell = row[i] if i < len(row) else None
            record[headers[idx]] = str(cell).strip() if cell is not None else ""
        data_rows.append(record)

    return {"headers": headers, "rows": data_rows, "total": len(data_rows)}


def add_row_to_sheet(path: Path, sheet: str, row_data: dict[str, str]) -> dict[str, Any]:
    """向指定 sheet 追加一行数据"""
    wb = openpyxl.load_workbook(path)
    if sheet not in wb.sheetnames:
        wb.close()
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")

    ws = wb[sheet]
    headers = [str(c.value).strip() if c.value else "" for c in ws[1]]
    valid_indices = [i for i, h in enumerate(headers) if h]

    # 构建新行
    new_row = [""] * ws.max_column
    for i in valid_indices:
        h = headers[i]
        new_row[i] = row_data.get(h, "")

    ws.append(new_row)
    wb.save(path)
    wb.close()

    record = {headers[i]: str(row_data.get(headers[i], "")) for i in valid_indices}
    return {"message": "新增成功", "row": record}


def update_row_in_sheet(path: Path, sheet: str, row_index: int, row_data: dict[str, str]) -> dict[str, Any]:
    """更新指定 sheet 的某一行（row_index 从 0 开始，0 = 第一条数据行）"""
    wb = openpyxl.load_workbook(path)
    if sheet not in wb.sheetnames:
        wb.close()
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")

    ws = wb[sheet]
    headers = [str(c.value).strip() if c.value else "" for c in ws[1]]
    valid_indices = [i for i, h in enumerate(headers) if h]

    # row_index=0 对应 Excel 第 2 行（第 1 行是表头）
    excel_row = row_index + 2
    if excel_row > ws.max_row:
        wb.close()
        raise HTTPException(status_code=404, detail=f"行索引超出范围: {row_index}")

    for i in valid_indices:
        h = headers[i]
        if h in row_data:
            ws.cell(row=excel_row, column=i + 1, value=row_data[h])

    wb.save(path)
    wb.close()

    record = {headers[i]: str(row_data.get(headers[i], ws.cell(row=excel_row, column=i + 1).value or "")) for i in valid_indices}
    return {"message": "更新成功", "row": record}


def delete_row_from_sheet(path: Path, sheet: str, row_index: int) -> dict[str, Any]:
    """删除指定 sheet 的某一行（row_index 从 0 开始）"""
    wb = openpyxl.load_workbook(path)
    if sheet not in wb.sheetnames:
        wb.close()
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")

    ws = wb[sheet]
    excel_row = row_index + 2
    if excel_row > ws.max_row:
        wb.close()
        raise HTTPException(status_code=404, detail=f"行索引超出范围: {row_index}")

    ws.delete_rows(excel_row, 1)
    wb.save(path)
    wb.close()

    return {"message": "删除成功", "row_index": row_index}


def export_sheet_to_bytes(path: Path, sheet: str) -> bytes:
    """导出指定 sheet 为 Excel 文件字节流"""
    wb = openpyxl.load_workbook(path)
    if sheet not in wb.sheetnames:
        wb.close()
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")

    # 创建新 wb 只保留目标 sheet
    from io import BytesIO
    new_wb = openpyxl.Workbook()
    src_ws = wb[sheet]
    dst_ws = new_wb.active
    dst_ws.title = sheet

    for row in src_ws.iter_rows(values_only=True):
        dst_ws.append(row)

    wb.close()

    buf = BytesIO()
    new_wb.save(buf)
    buf.seek(0)
    return buf.getvalue()


def import_rows_from_upload(path: Path, sheet: str, upload: UploadFile, max_rows: int = 500) -> dict[str, Any]:
    """从上传的 Excel 文件导入数据到指定 sheet（追加模式）"""
    from io import BytesIO

    content = upload.file.read()
    src_wb = openpyxl.load_workbook(BytesIO(content), read_only=True, data_only=True)
    src_ws = src_wb.active
    src_rows = list(src_ws.iter_rows(values_only=True))
    src_wb.close()

    if len(src_rows) < 2:
        return {"message": "上传文件无数据行", "imported": 0}

    wb = openpyxl.load_workbook(path)
    if sheet not in wb.sheetnames:
        wb.close()
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")

    ws = wb[sheet]
    headers = [str(c.value).strip() if c.value else "" for c in ws[1]]
    valid_indices = [i for i, h in enumerate(headers) if h]
    header_map = {headers[i]: i for i in valid_indices}

    src_headers = [str(c).strip() if c else "" for c in src_rows[0]]
    src_valid = {h: i for i, h in enumerate(src_headers) if h}

    imported = 0
    for row in src_rows[1:]:
        if all(c is None or str(c).strip() == "" for c in row):
            continue
        new_row = [""] * ws.max_column
        for h, src_i in src_valid.items():
            if h in header_map:
                cell = row[src_i] if src_i < len(row) else None
                new_row[header_map[h]] = str(cell).strip() if cell is not None else ""
        ws.append(new_row)
        imported += 1
        if imported >= max_rows:
            break

    wb.save(path)
    wb.close()

    return {"message": f"导入完成，共 {imported} 条", "imported": imported}
