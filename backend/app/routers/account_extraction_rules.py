"""账务数据提取规则表管理路由
- 数据源：DB（ext_account_rule 表，单 sheet "账务数据提取规则"）
- 形状与 extraction_rules.py 一致；更新行时同步勾稽公式（Task 5 sync_accounting_formulas）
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
from ..services.ufa.account_rule_sync import sync_accounting_formulas
from ..models.models import ExtAccountRule, User

router = APIRouter()
logger = logging.getLogger(__name__)

_FILENAME = "账务数据提取规则表.xlsx"

SHEET_CONFIGS: dict[str, SheetConfig] = {
    "账务数据提取规则": SheetConfig(
        model=ExtAccountRule,
        # col_names 显式声明在 column_map 中以控制列顺序（与 ext_naming_rule 同款先例）；
        # 直填由 expand_fields 逻辑接管。
        column_map={
            "file_keyword": "文件名关键词",
            "sheet_keyword": "Sheet名关键词",
            "table_name": "表格名",
            "header_rows": "标题行数",
            "project_col": "项目列",
            "data_start_col": "数据起始列",
            "col_count": "列数",
            "col_names": "列名",
            "share_handling": "份额处理",
            "fund_code_source": "基金代码来源",
            "fund_code_regex": "基金代码正则",
            "annual_table": "对应年报表格",
            "mid_table": "对应中报表格",
            "quarter_table": "对应季报表格",
            "extract_mode": "提取方式",
        },
        expand_fields={"col_names": "列名"},
        expand_max=8,
        search_columns=["file_keyword", "table_name"],
    ),
}


@router.get("/sheets")
def list_sheets(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return {"sheets": list_sheet_names(db, SHEET_CONFIGS), "filename": _FILENAME}


@router.get("")
def list_account_rules(
    sheet: str = Query("", description="Sheet 名称（空则返回第一个 sheet）"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=500),
    search: str = Query("", description="搜索关键词"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not sheet:
        sheet = next(iter(SHEET_CONFIGS))
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    result = list_sheet_data(db, config, page=page, page_size=page_size, search=search)
    result["sheet"] = sheet
    return result


@router.post("/rows")
def add_row_endpoint(
    sheet: str = Query(..., description="Sheet 名称"),
    payload: dict = ...,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    result = add_row(db, config, payload.get("data", payload))
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "新增失败"))
    result["rules_changed"] = notify_rules_changed(db, current_user.id, f"{sheet} 新增行")
    return {"row": result}


@router.put("/rows/{record_id}")
def update_row_endpoint(
    sheet: str = Query(..., description="Sheet 名称"),
    record_id: str = ...,
    payload: dict = ...,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    old_record = db.query(ExtAccountRule).filter(ExtAccountRule.id == record_id).first()
    if old_record is None:
        raise HTTPException(status_code=404, detail="记录不存在")
    old_snapshot = {
        "table_name": old_record.table_name,
        "col_names": list(old_record.col_names or []),
    }
    new_data = payload.get("data", payload)
    result = update_row(db, config, record_id, new_data)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "记录不存在"))
    db.refresh(old_record)
    synced = sync_accounting_formulas(
        db,
        old_snapshot,
        {"table_name": old_record.table_name, "col_names": list(old_record.col_names or [])},
    )
    result["synced_formulas"] = synced
    result["rules_changed"] = notify_rules_changed(db, current_user.id, f"{sheet} 更新行 {record_id}")
    return result


@router.delete("/rows/{record_id}")
def delete_row_endpoint(
    sheet: str = Query(..., description="Sheet 名称"),
    record_id: str = ...,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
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
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    file_content = await file.read()
    result = import_rows_from_upload(db, config, file_content, file.filename or "")
    result["rules_changed"] = notify_rules_changed(db, current_user.id, f"{sheet} 导入 Excel")
    return result
