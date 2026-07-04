"""
表格提取规则表管理路由
- 读取 docs/rule_engine/表格提取规则表.xlsx
- 支持 sheet 切换、分页、搜索、行级 CRUD、导入导出
- 数据与底层 Excel 文件持久化同步
"""

import logging
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from urllib.parse import quote

import openpyxl

from ..core.config import settings
from ..core.security import get_current_user, require_role
from ..core.excel_crud import (
    read_sheet_data,
    add_row_to_sheet,
    update_row_in_sheet,
    delete_row_from_sheet,
    export_sheet_to_bytes,
    import_rows_from_upload,
)
from ..models.models import User

router = APIRouter()
logger = logging.getLogger(__name__)

_EXCEL_FILENAME = "表格提取规则表.xlsx"


def _excel_path() -> Path:
    path = (settings.repo_root / "docs" / "rule_engine" / _EXCEL_FILENAME).resolve()
    if not path.exists():
        raise HTTPException(status_code=404, detail=f"文件不存在: {_EXCEL_FILENAME}")
    return path


@router.get("/sheets")
def list_sheets(current_user: User = Depends(get_current_user)):
    """列出表格提取规则表所有 sheet 名称"""
    path = _excel_path()
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    sheets = []
    for name in wb.sheetnames:
        ws = wb[name]
        row_count = ws.max_row - 1 if ws.max_row > 0 else 0
        sheets.append({"name": name, "rows": row_count})
    wb.close()
    return {"sheets": sheets, "filename": _EXCEL_FILENAME}


@router.get("")
def list_extraction_rules(
    sheet: str = Query("", description="Sheet 名称（空则返回第一个 sheet）"),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=500),
    search: str = Query("", description="搜索关键词"),
    report_type: str = Query("", description='报告类型筛选（年报/中报/季报），仅对"表格命名规则（关键词）" sheet 生效'),
    current_user: User = Depends(get_current_user),
):
    """读取指定 sheet 的表格提取规则数据（分页 + 搜索 + 报告类型筛选）"""
    path = _excel_path()
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)

    if not sheet:
        sheet = wb.sheetnames[0]
    if sheet not in wb.sheetnames:
        wb.close()
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")

    ws = wb[sheet]
    sheet_data = read_sheet_data(ws)
    wb.close()

    all_rows = sheet_data["rows"]
    headers = sheet_data["headers"]

    # 报告类型筛选（对含"报告类型"列的 sheet 生效：表格命名规则（关键词）、表格要素提取规则）
    if report_type.strip() and "报告类型" in headers:
        rt = report_type.strip()
        all_rows = [row for row in all_rows if row.get("报告类型", "") == rt]

    if search.strip():
        kw = search.strip().lower()
        all_rows = [row for row in all_rows if any(kw in str(v).lower() for v in row.values())]

    total = len(all_rows)
    start = (page - 1) * page_size
    page_rows = all_rows[start:start + page_size]

    return {
        "sheet": sheet,
        "headers": headers,
        "items": page_rows,
        "total": total,
        "page": page,
        "page_size": page_size,
        "total_pages": (total + page_size - 1) // page_size if total > 0 else 0,
    }


class RowData(BaseModel):
    data: dict[str, str]


@router.post("/rows")
def add_row(
    sheet: str = Query(..., description="Sheet 名称"),
    payload: RowData = ...,
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """新增一行数据"""
    path = _excel_path()
    result = add_row_to_sheet(path, sheet, payload.data)
    return result


@router.put("/rows/{row_index}")
def update_row(
    sheet: str = Query(..., description="Sheet 名称"),
    row_index: int = ...,
    payload: RowData = ...,
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """更新指定行数据"""
    path = _excel_path()
    result = update_row_in_sheet(path, sheet, row_index, payload.data)
    return result


@router.delete("/rows/{row_index}")
def delete_row(
    sheet: str = Query(..., description="Sheet 名称"),
    row_index: int = ...,
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """删除指定行数据"""
    path = _excel_path()
    result = delete_row_from_sheet(path, sheet, row_index)
    return result


@router.get("/export")
def export_sheet(
    sheet: str = Query(..., description="Sheet 名称"),
    current_user: User = Depends(get_current_user),
):
    """导出指定 sheet 为 Excel 文件"""
    path = _excel_path()
    content = export_sheet_to_bytes(path, sheet)
    filename = f"{_EXCEL_FILENAME.replace('.xlsx', '')}_{sheet}.xlsx"
    return StreamingResponse(
        iter([content]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.post("/import")
def import_rows(
    sheet: str = Query(..., description="Sheet 名称"),
    file: UploadFile = File(...),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """从上传的 Excel 文件导入数据到指定 sheet（追加模式）"""
    path = _excel_path()
    result = import_rows_from_upload(path, sheet, file)
    return result
