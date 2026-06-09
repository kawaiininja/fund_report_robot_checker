"""基金产品管理路由"""

import io
import logging
from datetime import date, datetime

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field

from ..core.database import get_db
from ..core.security import require_role
from ..models.models import Fund, User

logger = logging.getLogger(__name__)

router = APIRouter()


class FundCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=10, description="基金代码")
    name: str = Field(..., min_length=1, max_length=200, description="基金名称")
    type: str | None = Field(None, max_length=30, description="基金类型")
    stage: str | None = Field(None, max_length=20, description="产品阶段")
    established_date: date | None = Field(None, description="产品成立日")
    last_operation_date: date | None = Field(None, description="最后运作日")


class FundUpdate(BaseModel):
    code: str | None = Field(None, min_length=1, max_length=10, description="基金代码")
    name: str | None = Field(None, min_length=1, max_length=200, description="基金名称")
    type: str | None = Field(None, max_length=30, description="基金类型")
    stage: str | None = Field(None, max_length=20, description="产品阶段")
    established_date: date | None = Field(None, description="产品成立日")
    last_operation_date: date | None = Field(None, description="最后运作日")


def _fund_to_dict(f: Fund) -> dict:
    return {
        "id": str(f.id),
        "code": f.code,
        "name": f.name,
        "type": f.type,
        "stage": f.stage,
        "established_date": f.established_date.isoformat() if f.established_date else None,
        "last_operation_date": f.last_operation_date.isoformat() if f.last_operation_date else None,
        "created_at": f.created_at.isoformat() if f.created_at else None,
        "updated_at": f.updated_at.isoformat() if f.updated_at else None,
    }


@router.get("/funds")
async def list_funds(
    search: str | None = Query(None, description="按基金代码或名称模糊搜索"),
    type: str | None = Query(None, description="按投资类型筛选"),
    stage: str | None = Query(None, description="按产品阶段筛选"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "reviewer", "auditor")),
):
    """基金产品列表（支持模糊搜索、类型/阶段筛选、分页）"""
    query = db.query(Fund)
    if search:
        pattern = f"%{search}%"
        query = query.filter((Fund.code.ilike(pattern)) | (Fund.name.ilike(pattern)))
    if type:
        query = query.filter(Fund.type == type)
    if stage:
        query = query.filter(Fund.stage == stage)

    total = query.count()
    items = query.order_by(Fund.code).offset((page - 1) * page_size).limit(page_size).all()

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [_fund_to_dict(f) for f in items],
    }


@router.get("/funds/filters")
async def get_fund_filters(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "reviewer", "auditor")),
):
    """获取基金产品的可选筛选值（投资类型、产品阶段）"""
    from sqlalchemy import distinct
    types = [row[0] for row in db.query(distinct(Fund.type)).filter(Fund.type.isnot(None)).order_by(Fund.type).all()]
    stages = [row[0] for row in db.query(distinct(Fund.stage)).filter(Fund.stage.isnot(None)).order_by(Fund.stage).all()]
    return {"types": types, "stages": stages}


@router.post("/funds")
async def create_fund(
    body: FundCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """新增基金产品"""
    existing = db.query(Fund).filter(Fund.code == body.code).first()
    if existing:
        raise HTTPException(status_code=409, detail=f"基金代码 {body.code} 已存在")

    fund = Fund(
        code=body.code,
        name=body.name,
        type=body.type,
        stage=body.stage,
        established_date=body.established_date,
        last_operation_date=body.last_operation_date,
    )
    db.add(fund)
    db.commit()
    db.refresh(fund)

    return _fund_to_dict(fund)


@router.put("/funds/{fund_id}")
async def update_fund(
    fund_id: str,
    body: FundUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """编辑基金产品"""
    fund = db.query(Fund).filter(Fund.id == fund_id).first()
    if not fund:
        raise HTTPException(status_code=404, detail="基金产品不存在")

    if body.code is not None and body.code != fund.code:
        existing = db.query(Fund).filter(Fund.code == body.code).first()
        if existing:
            raise HTTPException(status_code=409, detail=f"基金代码 {body.code} 已存在")
        fund.code = body.code

    if body.name is not None:
        fund.name = body.name
    if body.type is not None:
        fund.type = body.type
    if body.stage is not None:
        fund.stage = body.stage
    if body.established_date is not None:
        fund.established_date = body.established_date
    if body.last_operation_date is not None:
        fund.last_operation_date = body.last_operation_date

    db.commit()
    db.refresh(fund)

    return _fund_to_dict(fund)


@router.delete("/funds/{fund_id}")
async def delete_fund(
    fund_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """删除基金产品"""
    fund = db.query(Fund).filter(Fund.id == fund_id).first()
    if not fund:
        raise HTTPException(status_code=404, detail="基金产品不存在")

    # 检查是否有关联报告
    from ..models.models import Report
    report_count = db.query(Report).filter(Report.fund_id == fund.id).count()
    if report_count > 0:
        raise HTTPException(status_code=409, detail=f"该基金下有 {report_count} 份关联报告，无法删除")

    db.delete(fund)
    db.commit()

    return {"message": "删除成功"}


@router.post("/funds/import")
async def import_funds(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """批量导入基金产品（从 Excel 文件）

    Excel 需包含表头：产品代码、产品名称、投资类型、产品阶段、产品成立日、最后运作日
    按产品代码做 upsert：已存在则更新，不存在则新增
    """
    if not file.filename:
        raise HTTPException(status_code=400, detail="缺少文件名")

    ext = file.filename.lower().rsplit(".", 1)[-1] if "." in file.filename else ""
    if ext not in ("xlsx", "xls"):
        raise HTTPException(status_code=400, detail="仅支持 Excel 文件（.xlsx/.xls）")

    try:
        import openpyxl
    except ImportError:
        raise HTTPException(status_code=500, detail="服务器缺少 openpyxl 依赖")

    content = await file.read()
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), read_only=True)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"文件解析失败: {e}")

    ws = wb.active
    rows = list(ws.iter_rows(values_only=True))
    if len(rows) < 2:
        raise HTTPException(status_code=400, detail="Excel 文件为空或仅有表头")

    # 验证表头
    header = [str(c).strip() if c else "" for c in rows[0]]
    col_code = _find_col(header, ["产品代码", "基金代码", "code"])
    col_name = _find_col(header, ["产品名称", "基金名称", "name"])
    if col_code is None or col_name is None:
        raise HTTPException(status_code=400, detail="Excel 缺少必要列：产品代码、产品名称")

    col_type = _find_col(header, ["投资类型", "基金类型", "type"])
    col_stage = _find_col(header, ["产品阶段", "stage"])
    col_est = _find_col(header, ["产品成立日", "成立日", "established_date"])
    col_last = _find_col(header, ["最后运作日", "last_operation_date"])

    created = 0
    updated = 0
    skipped = 0

    for row in rows[1:]:
        code = str(row[col_code] or "").strip() if col_code is not None and row[col_code] is not None else ""
        name = str(row[col_name] or "").strip() if col_name is not None and row[col_name] is not None else ""
        if not code or not name:
            skipped += 1
            continue

        fund_type = str(row[col_type] or "").strip() if col_type is not None and row[col_type] is not None else None
        fund_stage = str(row[col_stage] or "").strip() if col_stage is not None and row[col_stage] is not None else None

        est_date = _parse_date(row[col_est]) if col_est is not None else None
        last_date = _parse_date(row[col_last]) if col_last is not None else None

        existing = db.query(Fund).filter(Fund.code == code).first()
        if existing:
            existing.name = name
            if fund_type is not None:
                existing.type = fund_type or None
            if fund_stage is not None:
                existing.stage = fund_stage or None
            if est_date is not None:
                existing.established_date = est_date
            if last_date is not None:
                existing.last_operation_date = last_date
            updated += 1
        else:
            fund = Fund(
                code=code,
                name=name,
                type=fund_type or None,
                stage=fund_stage or None,
                established_date=est_date,
                last_operation_date=last_date,
            )
            db.add(fund)
            created += 1

    db.commit()
    wb.close()

    logger.info("基金产品导入完成: 新增 %d, 更新 %d, 跳过 %d", created, updated, skipped)
    return {
        "success": True,
        "created": created,
        "updated": updated,
        "skipped": skipped,
        "total_processed": created + updated + skipped,
    }


def _find_col(header: list[str], candidates: list[str]) -> int | None:
    """在表头中查找匹配的列索引"""
    for i, h in enumerate(header):
        if h in candidates:
            return i
    return None


def _parse_date(value) -> date | None:
    """解析 Excel 中的日期值"""
    if value is None:
        return None
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    s = str(value).strip()
    if not s:
        return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y年%m月%d日"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None
