"""
表格提取规则表管理路由
- 数据源：DB（ext_element_rule / ext_naming_rule / ext_rule_31 表）
- 支持 sheet 切换、分页、搜索、行级 CRUD、导入导出
- 对应设计文档：docs/superpowers/specs/2026-07-16-excel-to-db-migration-design.md §3
"""

import logging
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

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
from ..models.models import ExtElementRule, ExtNamingRule, ExtRule31, User

router = APIRouter()
logger = logging.getLogger(__name__)

_FILENAME = "表格提取规则表.xlsx"

SHEET_CONFIGS: dict[str, SheetConfig] = {
    "表格要素提取规则": SheetConfig(
        model=ExtElementRule,
        column_map={
            "report_type": "报告类型",
            "table_name": "表格名称",
            "total_cols": "表格总列数",
            "item_col": "项目所在列",
            "data_start_col": "数据起始列",
            "item_start_row": "项目起始行",
            "split_col": "分割列",
            "split_keyword": "分割关键词",
        },
        expand_fields={"column_names": "列名"},
        expand_max=18,
        search_columns=["table_name"],
        report_type_column="report_type",
    ),
    "表格命名规则（关键词）": SheetConfig(
        model=ExtNamingRule,
        # keywords / table_names 显式声明在 column_map 中以控制列顺序，
        # 与 Excel 原始 sheet 一致：报告类型 → 表格内容关键词 → 表格名称1~6。
        # 因二者同时在 join_fields / expand_fields 中，_row_to_dict 与
        # _dict_to_model_data 会跳过 column_map 直填、改由展开/join 逻辑处理。
        column_map={
            "report_type": "报告类型",
            "keywords": "表格内容关键词",
            "table_names": "表格名称",
        },
        expand_fields={"table_names": "表格名称"},
        expand_max=6,
        join_fields={"keywords": "表格内容关键词"},
        join_separator="&",
        search_columns=[],
        report_type_column="report_type",
    ),
    "3.1 主要会计数据和财务指标提取规则": SheetConfig(
        model=ExtRule31,
        column_map={
            "share_count": "2.1 基金基本情况列数",
        },
        expand_fields={"column_names": "列名"},
        expand_max=21,
        search_columns=[],
    ),
}


@router.get("/sheets")
def list_sheets(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """列出表格提取规则表所有 sheet 名称"""
    return {"sheets": list_sheet_names(db, SHEET_CONFIGS), "filename": _FILENAME}


@router.get("")
def list_extraction_rules(
    sheet: str = Query("", description="Sheet 名称（空则返回第一个 sheet）"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=500),
    search: str = Query("", description="搜索关键词"),
    report_type: str = Query("", description="报告类型筛选"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """读取指定 sheet 的表格提取规则数据（分页 + 搜索 + 报告类型筛选）"""
    if not sheet:
        sheet = next(iter(SHEET_CONFIGS))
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
