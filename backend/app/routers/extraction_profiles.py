"""
提取规则配置路由
按文档类型定义数据提取规则与文字审核范围
仅 admin / rule_admin 可操作
"""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy.orm import Session
from uuid import UUID

from ..core.database import get_db
from ..core.security import require_role
from ..models.models import ExtractionProfile, User
from ..schemas.extraction_profile import (
    ExtractionProfileListResponse,
    ExtractionProfileDetailResponse,
    ExtractionProfileCreateResponse,
    ExtractionProfileUpdateResponse,
)

router = APIRouter()


class ExtractionProfileCreate(BaseModel):
    doc_type: str
    version: str = "v1"
    description: str = ""
    data_rules: List[dict] = []
    text_sections: List[str] = []
    classify_patterns: List[dict] = []
    enabled: bool = True


class ExtractionProfileUpdate(BaseModel):
    version: Optional[str] = None
    description: Optional[str] = None
    data_rules: Optional[List[dict]] = None
    text_sections: Optional[List[str]] = None
    classify_patterns: Optional[List[dict]] = None
    enabled: Optional[bool] = None


@router.get("", response_model=ExtractionProfileListResponse)
def list_profiles(
    doc_type: Optional[str] = Query(None),
    enabled_only: bool = Query(False),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin", "auditor", "reviewer")),
):
    """提取规则配置列表"""
    q = db.query(ExtractionProfile)
    if doc_type:
        q = q.filter(ExtractionProfile.doc_type == doc_type)
    if enabled_only:
        q = q.filter(ExtractionProfile.enabled == True)

    profiles = q.order_by(ExtractionProfile.doc_type).all()
    return {
        "items": [
            {
                "id": str(p.id),
                "doc_type": p.doc_type,
                "version": p.version,
                "description": p.description,
                "data_rules": p.data_rules,
                "text_sections": p.text_sections,
                "classify_patterns": p.classify_patterns,
                "enabled": p.enabled,
                "created_at": p.created_at.isoformat() if p.created_at else None,
            }
            for p in profiles
        ],
        "total": len(profiles),
    }


@router.get("/{profile_id}", response_model=ExtractionProfileDetailResponse)
def get_profile(
    profile_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin", "auditor", "reviewer")),
):
    """提取规则配置详情"""
    try:
        uid = UUID(profile_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的ID")

    p = db.query(ExtractionProfile).filter(ExtractionProfile.id == uid).first()
    if not p:
        raise HTTPException(status_code=404, detail="配置不存在")

    return {
        "id": str(p.id),
        "doc_type": p.doc_type,
        "version": p.version,
        "description": p.description,
        "data_rules": p.data_rules,
        "text_sections": p.text_sections,
        "classify_patterns": p.classify_patterns,
        "enabled": p.enabled,
        "created_at": p.created_at.isoformat() if p.created_at else None,
    }


@router.post("", response_model=ExtractionProfileCreateResponse)
def create_profile(
    body: ExtractionProfileCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """创建提取规则配置"""
    existing = db.query(ExtractionProfile).filter(ExtractionProfile.doc_type == body.doc_type).first()
    if existing:
        raise HTTPException(status_code=400, detail="该文档类型的配置已存在")

    p = ExtractionProfile(**body.model_dump())
    db.add(p)
    db.commit()
    db.refresh(p)
    return {"id": str(p.id), "doc_type": p.doc_type, "message": "创建成功"}


@router.patch("/{profile_id}", response_model=ExtractionProfileUpdateResponse)
def update_profile(
    profile_id: str,
    body: ExtractionProfileUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """更新提取规则配置"""
    try:
        uid = UUID(profile_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的ID")

    p = db.query(ExtractionProfile).filter(ExtractionProfile.id == uid).first()
    if not p:
        raise HTTPException(status_code=404, detail="配置不存在")

    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(p, field, value)
    db.commit()
    return {"id": profile_id, "message": "更新成功"}


@router.delete("/{profile_id}", response_model=ExtractionProfileUpdateResponse)
def delete_profile(
    profile_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """删除提取规则配置"""
    try:
        uid = UUID(profile_id)
    except ValueError:
        raise HTTPException(status_code=400, detail="无效的ID")

    p = db.query(ExtractionProfile).filter(ExtractionProfile.id == uid).first()
    if not p:
        raise HTTPException(status_code=404, detail="配置不存在")
    db.delete(p)
    db.commit()
    return {"id": profile_id, "message": "删除成功"}
