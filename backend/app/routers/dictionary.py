"""字典管理路由 —— 维护角色、数据权限范围等下拉选项"""

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from ..core.database import get_db
from ..core.security import require_role, get_current_user
from ..models.models import Dictionary, User
from ..schemas.dictionary import DictionaryCreate, DictionaryItem, DictionaryUpdate
from ..services.audit_logger import log_action

router = APIRouter()


@router.get("/dictionary", response_model=list[DictionaryItem])
async def list_dictionary(
    dict_type: str | None = Query(None, description="按字典类型过滤：role / data_scope"),
    is_active: bool | None = Query(None, description="按启用状态过滤"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """查询字典列表（所有登录用户可查）"""
    query = db.query(Dictionary)
    if dict_type:
        query = query.filter(Dictionary.dict_type == dict_type)
    if is_active is not None:
        query = query.filter(Dictionary.is_active == is_active)
    items = query.order_by(Dictionary.dict_type, Dictionary.sort_order).all()
    return items


@router.post("/dictionary", response_model=DictionaryItem, status_code=201)
async def create_dictionary(
    body: DictionaryCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """新增字典项（仅管理员）"""
    existing = db.query(Dictionary).filter(
        Dictionary.dict_type == body.dict_type,
        Dictionary.code == body.code,
    ).first()
    if existing:
        raise HTTPException(status_code=409, detail={"code": "DUPLICATE_CODE", "message": "该字典类型下编码已存在"})

    item = Dictionary(
        dict_type=body.dict_type,
        code=body.code,
        label=body.label,
        sort_order=body.sort_order,
        is_active=body.is_active,
    )
    db.add(item)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "DUPLICATE_CODE", "message": "该字典类型下编码已存在"})
    db.refresh(item)

    log_action(
        db,
        user_id=current_user.id,
        action="create_dictionary",
        target_type="dictionary",
        target_id=str(item.id),
        new_value={"dict_type": item.dict_type, "code": item.code, "label": item.label},
        ip_address=request.client.host if request.client else None,
    )

    return item


@router.put("/dictionary/{item_id}", response_model=DictionaryItem)
async def update_dictionary(
    item_id: str,
    body: DictionaryUpdate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """编辑字典项（仅管理员）"""
    item = db.query(Dictionary).filter(Dictionary.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "字典项不存在"})

    if all(v is None for v in (body.code, body.label, body.sort_order, body.is_active)):
        raise HTTPException(status_code=400, detail={"code": "NO_FIELDS", "message": "未提供任何更新字段"})

    old_value = {"dict_type": item.dict_type, "code": item.code, "label": item.label, "sort_order": item.sort_order, "is_active": item.is_active}

    if body.code is not None and body.code != item.code:
        existing = db.query(Dictionary).filter(
            Dictionary.dict_type == item.dict_type,
            Dictionary.code == body.code,
            Dictionary.id != item.id,
        ).first()
        if existing:
            raise HTTPException(status_code=409, detail={"code": "DUPLICATE_CODE", "message": "该字典类型下编码已存在"})
        item.code = body.code

    if body.label is not None:
        item.label = body.label
    if body.sort_order is not None:
        item.sort_order = body.sort_order
    if body.is_active is not None:
        item.is_active = body.is_active

    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail={"code": "DUPLICATE_CODE", "message": "该字典类型下编码已存在"})
    db.refresh(item)

    new_value = {"dict_type": item.dict_type, "code": item.code, "label": item.label, "sort_order": item.sort_order, "is_active": item.is_active}

    log_action(
        db,
        user_id=current_user.id,
        action="update_dictionary",
        target_type="dictionary",
        target_id=str(item.id),
        old_value=old_value,
        new_value=new_value,
        ip_address=request.client.host if request.client else None,
    )

    return item


@router.delete("/dictionary/{item_id}")
async def delete_dictionary(
    item_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """删除字典项（仅管理员）"""
    item = db.query(Dictionary).filter(Dictionary.id == item_id).first()
    if not item:
        raise HTTPException(status_code=404, detail={"code": "NOT_FOUND", "message": "字典项不存在"})

    old_value = {"dict_type": item.dict_type, "code": item.code, "label": item.label}

    db.delete(item)
    db.commit()

    log_action(
        db,
        user_id=current_user.id,
        action="delete_dictionary",
        target_type="dictionary",
        target_id=item_id,
        old_value=old_value,
        ip_address=request.client.host if request.client else None,
    )

    return {"status": "deleted", "id": item_id}
