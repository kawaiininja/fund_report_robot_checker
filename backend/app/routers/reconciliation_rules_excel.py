"""
勾稽规则表管理路由
- 数据源：DB（recon_current_rule / recon_cross_rule / recon_audit_report_rule / recon_accounting_data_rule 表）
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
from ..models.models import (
    ReconCurrentRule,
    ReconCrossRule,
    ReconAuditReportRule,
    ReconAccountingDataRule,
    User,
)
from ..services.ufa.rule_change import notify_rules_changed, validate_recon_formula

_FORMULA_HEADER = "勾稽公式"

router = APIRouter()
logger = logging.getLogger(__name__)

_FILENAME = "勾稽规则表.xlsx"

SHEET_CONFIGS: dict[str, SheetConfig] = {
    "当期勾稽": SheetConfig(
        model=ReconCurrentRule,
        column_map={
            "rule_no": "序号",
            "formula": "勾稽公式",
            "skip_new_fund": "排除新基金",
            "skip_cross": "不适用跨期",
            "remark": "备注",
        },
        join_fields={
            "applicable_fund_types": "适用基金类型",
            "excluded_fund_types": "排除基金类型",
            "applicable_fund_codes": "适用基金代码",
            "excluded_fund_codes": "排除基金代码",
            "applicable_report_types": "适用报告类型",
        },
        search_columns=["formula", "rule_no"],
    ),
    "跨期勾稽": SheetConfig(
        model=ReconCrossRule,
        column_map={
            "rule_no": "序号",
            "formula": "勾稽公式",
            "skip_new_fund": "排除新基金",
            "skip_cross": "不适用跨期",
            "remark": "备注",
        },
        join_fields={
            "applicable_fund_types": "适用基金类型",
            "excluded_fund_types": "排除基金类型",
            "applicable_fund_codes": "适用基金代码",
            "excluded_fund_codes": "排除基金代码",
            "applicable_report_types": "适用报告类型",
        },
        search_columns=["formula", "rule_no"],
    ),
    "审计报告勾稽": SheetConfig(
        model=ReconAuditReportRule,
        column_map={
            "rule_no": "序号",
            "formula": "勾稽公式",
            "skip_new_fund": "排除新基金",
            "skip_cross": "不适用跨期",
            "remark": "备注",
        },
        join_fields={
            "applicable_fund_types": "适用基金类型",
            "excluded_fund_types": "排除基金类型",
            "applicable_fund_codes": "适用基金代码",
            "excluded_fund_codes": "排除基金代码",
            "applicable_report_types": "适用报告类型",
        },
        search_columns=["formula", "rule_no"],
    ),
    "账务数据勾稽": SheetConfig(
        model=ReconAccountingDataRule,
        column_map={
            "rule_no": "序号",
            "formula": "勾稽公式",
            "skip_new_fund": "排除新基金",
            "skip_cross": "不适用跨期",
            "remark": "备注",
        },
        join_fields={
            "applicable_fund_types": "适用基金类型",
            "excluded_fund_types": "排除基金类型",
            "applicable_fund_codes": "适用基金代码",
            "excluded_fund_codes": "排除基金代码",
            "applicable_report_types": "适用报告类型",
        },
        search_columns=["formula", "rule_no"],
    ),
}


@router.get("/sheets")
def list_sheets(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """列出勾稽规则表所有 sheet 名称"""
    return {"sheets": list_sheet_names(db, SHEET_CONFIGS), "filename": _FILENAME}


@router.get("")
def list_reconciliation_rules(
    sheet: str = Query("", description="Sheet 名称（空则返回第一个 sheet）"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=500),
    search: str = Query("", description="搜索关键词"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """读取指定 sheet 的勾稽规则数据（分页 + 搜索）"""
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
    )
    result["sheet"] = sheet
    return result


@router.post("/validate")
def validate_formula_endpoint(
    payload: dict,
    current_user: User = Depends(get_current_user),
):
    """在线校验勾稽公式：语法错误返回 valid=false，语义问题作为 warnings 返回。"""
    return validate_recon_formula(
        payload.get("formula", ""),
        rule_no=payload.get("rule_no", ""),
        rule_sheet=payload.get("sheet", ""),
    )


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
    data = payload.get("data", payload)
    check = _validate_formula_in_payload(data, sheet)
    result = add_row(db, config, data)
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "新增失败"))
    result["warnings"] = check["warnings"]
    result["rules_changed"] = notify_rules_changed(
        db, current_user.id, f"{sheet} 新增规则"
    )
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
    data = payload.get("data", payload)
    check = _validate_formula_in_payload(data, sheet)
    result = update_row(db, config, record_id, data)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "记录不存在"))
    result["warnings"] = check["warnings"]
    result["rules_changed"] = notify_rules_changed(
        db, current_user.id, f"{sheet} 更新规则 {record_id}"
    )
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
    result["rules_changed"] = notify_rules_changed(
        db, current_user.id, f"{sheet} 删除规则 {record_id}"
    )
    return result


def _validate_formula_in_payload(data: dict, sheet: str) -> dict:
    """payload 中含勾稽公式字段时做语法校验，语法错误直接 400。"""
    if _FORMULA_HEADER not in data:
        return {"warnings": []}
    check = validate_recon_formula(
        data.get(_FORMULA_HEADER, ""),
        rule_no=data.get("序号", ""),
        rule_sheet=sheet,
    )
    if not check["valid"]:
        raise HTTPException(
            status_code=400,
            detail=f"勾稽公式语法错误: {check['error']}",
        )
    return check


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
