"""规则相关 Schemas"""

from pydantic import BaseModel


class RuleOut(BaseModel):
    id: str
    parent_id: str | None = None
    category: str
    code: str
    name: str
    description: str | None = None
    expression: str | None = None
    severity: str = "warning"
    enabled: bool = True
    created_at: str | None = None

    model_config = {"from_attributes": True}


class RuleListOut(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[RuleOut]


class RuleCreate(BaseModel):
    category: str
    code: str
    name: str
    description: str | None = None
    expression: str | None = None
    severity: str = "warning"
    parent_id: str | None = None
