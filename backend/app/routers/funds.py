"""基金产品管理路由"""

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session
from pydantic import BaseModel, Field

from ..core.database import get_db
from ..core.security import require_role
from ..models.models import Fund, User

router = APIRouter()


class FundCreate(BaseModel):
    code: str = Field(..., min_length=1, max_length=10, description="基金代码")
    name: str = Field(..., min_length=1, max_length=100, description="基金名称")
    type: str | None = Field(None, max_length=20, description="基金类型")


class FundUpdate(BaseModel):
    code: str | None = Field(None, min_length=1, max_length=10, description="基金代码")
    name: str | None = Field(None, min_length=1, max_length=100, description="基金名称")
    type: str | None = Field(None, max_length=20, description="基金类型")


def _fund_to_dict(f: Fund) -> dict:
    return {
        "id": str(f.id),
        "code": f.code,
        "name": f.name,
        "type": f.type,
        "created_at": f.created_at.isoformat() if f.created_at else None,
        "updated_at": f.updated_at.isoformat() if f.updated_at else None,
    }


@router.get("/funds")
async def list_funds(
    search: str | None = Query(None, description="按基金代码或名称模糊搜索"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "reviewer", "auditor")),
):
    """基金产品列表（支持模糊搜索、分页）"""
    query = db.query(Fund)
    if search:
        pattern = f"%{search}%"
        query = query.filter((Fund.code.ilike(pattern)) | (Fund.name.ilike(pattern)))

    total = query.count()
    items = query.order_by(Fund.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()

    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "items": [_fund_to_dict(f) for f in items],
    }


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

    fund = Fund(code=body.code, name=body.name, type=body.type)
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
