"""RuleConfig 动态规则 CRUD API。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import require_role
from ..models.models import RuleConfig

router = APIRouter()


class RuleConfigOut(BaseModel):
    id: str
    rule_code: str
    name: str
    description: str | None
    rule_type: str
    dsl_expression: str | None
    thresholds: dict[str, Any] | None
    enabled: bool
    severity: str
    created_at: datetime | None
    updated_at: datetime | None

    class Config:
        from_attributes = True


class RuleConfigCreate(BaseModel):
    rule_code: str
    name: str
    description: str | None = None
    rule_type: str = "dsl"
    dsl_expression: str | None = None
    thresholds: dict[str, Any] | None = None
    enabled: bool = True
    severity: str = "warning"


class RuleConfigUpdate(BaseModel):
    name: str | None = None
    description: str | None = None
    dsl_expression: str | None = None
    thresholds: dict[str, Any] | None = None
    enabled: bool | None = None
    severity: str | None = None


def _to_out(row: RuleConfig) -> RuleConfigOut:
    return RuleConfigOut(
        id=str(row.id),
        rule_code=row.rule_code,
        name=row.name,
        description=row.description,
        rule_type=row.rule_type,
        dsl_expression=row.dsl_expression,
        thresholds=row.thresholds,
        enabled=row.enabled,
        severity=row.severity,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


@router.get("/rule-configs", response_model=list[RuleConfigOut])
def list_rule_configs(
    db: Session = Depends(get_db),
    _user=Depends(require_role("admin")),
):
    rows = db.query(RuleConfig).order_by(RuleConfig.rule_code).all()
    return [_to_out(r) for r in rows]


@router.post("/rule-configs", response_model=RuleConfigOut)
def create_rule_config(
    body: RuleConfigCreate,
    db: Session = Depends(get_db),
    _user=Depends(require_role("admin")),
):
    if db.query(RuleConfig).filter(RuleConfig.rule_code == body.rule_code).first():
        raise HTTPException(400, f"规则 {body.rule_code} 已存在")
    row = RuleConfig(**body.model_dump())
    db.add(row)
    db.commit()
    db.refresh(row)
    return _to_out(row)


@router.patch("/rule-configs/{config_id}", response_model=RuleConfigOut)
def update_rule_config(
    config_id: uuid.UUID,
    body: RuleConfigUpdate,
    db: Session = Depends(get_db),
    _user=Depends(require_role("admin")),
):
    row = db.query(RuleConfig).filter(RuleConfig.id == config_id).first()
    if not row:
        raise HTTPException(404, "规则配置不存在")
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(row, k, v)
    row.updated_at = datetime.now(timezone.utc)
    db.commit()
    db.refresh(row)
    return _to_out(row)


@router.delete("/rule-configs/{config_id}")
def delete_rule_config(
    config_id: uuid.UUID,
    db: Session = Depends(get_db),
    _user=Depends(require_role("admin")),
):
    row = db.query(RuleConfig).filter(RuleConfig.id == config_id).first()
    if not row:
        raise HTTPException(404, "规则配置不存在")
    db.delete(row)
    db.commit()
    return {"ok": True}
