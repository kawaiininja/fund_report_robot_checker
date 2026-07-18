"""
基金信息表管理路由
- 数据源：DB（fund_category_info / fund_table_info 表）
- 支持 sheet 切换、分页、搜索、行级 CRUD、导入导出
- 对应设计文档：docs/superpowers/specs/2026-07-16-excel-to-db-migration-design.md §3
"""

import logging
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from fastapi.responses import StreamingResponse

from ..core.database import get_db
from ..core.db_sheet_crud import (
    SheetConfig,
    list_sheet_data,
    add_row,
    update_row,
    delete_row,
    export_sheet_to_bytes,
    import_rows_from_upload,
    list_sheet_names,
)
from ..core.security import get_current_user, require_role
from ..services.ufa.rule_change import notify_rules_changed
from ..models.models import FundCategoryInfo, FundTableInfo, User
from sqlalchemy.orm import Session

router = APIRouter()
logger = logging.getLogger(__name__)

# ---- Sheet → Table 配置 ----

SHEET_CONFIGS: dict[str, SheetConfig] = {
    "基金类别信息": SheetConfig(
        model=FundCategoryInfo,
        column_map={
            "fund_code": "基金代码",
            "fund_name": "基金名称",
            "fund_type": "基金类型",
        },
        search_columns=["fund_code", "fund_name"],
    ),
    "基金表格信息": SheetConfig(
        model=FundTableInfo,
        column_map={
            "fund_code": "基金代码",
            "report_type": "报告类型",
            "collected_sheet_names": "采集到的sheet名称",
        },
        search_columns=["fund_code"],
        report_type_column="report_type",
    ),
}

_FILENAME = "基金信息表.xlsx"


@router.get("/sheets")
def list_sheets(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """列出基金信息表所有 sheet 名称"""
    return {"sheets": list_sheet_names(db, SHEET_CONFIGS), "filename": _FILENAME}


@router.get("")
def list_fund_info(
    sheet: str = Query("基金类别信息", description="Sheet 名称"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=500),
    search: str = Query("", description="搜索关键词"),
    report_type: str = Query("", description='报告类型筛选（年报/中报/季报），仅对"基金表格信息" sheet 生效'),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """读取指定 sheet 的基金信息数据（分页 + 搜索 + 报告类型筛选）"""
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")

    result = list_sheet_data(
        db, config,
        page=page,
        page_size=page_size,
        search=search,
        report_type=report_type,
    )
    result["sheet"] = sheet
    return result


class RowData:
    def __init__(self, data: dict):
        self.data = data


@router.post("/rows")
def add_row_endpoint(
    sheet: str = Query(..., description="Sheet 名称"),
    payload: dict = ...,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """新增一行数据"""
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    result = add_row(db, config, payload.get("data", payload))
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "新增失败"))
    result["rules_changed"] = notify_rules_changed(db, current_user.id, f"{sheet} 新增行")
    return result


@router.put("/rows/{record_id}")
def update_row_endpoint(
    sheet: str = Query(..., description="Sheet 名称"),
    record_id: str = ...,
    payload: dict = ...,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """更新指定行数据"""
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    result = update_row(db, config, record_id, payload.get("data", payload))
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "记录不存在"))
    result["rules_changed"] = notify_rules_changed(db, current_user.id, f"{sheet} 更新行 {record_id}")
    return result


@router.delete("/rows/{record_id}")
def delete_row_endpoint(
    sheet: str = Query(..., description="Sheet 名称"),
    record_id: str = ...,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """删除指定行数据"""
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    result = delete_row(db, config, record_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "记录不存在"))
    result["rules_changed"] = notify_rules_changed(db, current_user.id, f"{sheet} 删除行 {record_id}")
    return result


@router.get("/export")
def export_sheet(
    sheet: str = Query(..., description="Sheet 名称"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """导出指定 sheet 为 Excel 文件"""
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    content = export_sheet_to_bytes(db, config)
    filename = f"{_FILENAME.replace('.xlsx', '')}_{sheet}.xlsx"
    return StreamingResponse(
        iter([content]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.post("/import")
async def import_rows(
    sheet: str = Query(..., description="Sheet 名称"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """从上传的 Excel 文件导入数据到指定 sheet（追加模式）"""
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    file_content = await file.read()
    result = import_rows_from_upload(db, config, file_content, file.filename or "")
    result["rules_changed"] = notify_rules_changed(db, current_user.id, f"{sheet} 导入 Excel")
    return result
