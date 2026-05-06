"""问题相关 Schemas"""

from pydantic import BaseModel


class IssueOut(BaseModel):
    id: str
    report_id: str
    severity: str
    section: str | None = None
    section_title: str | None = None
    title: str
    description: str | None = None
    rule_id: str | None = None
    highlight_pos: dict | None = None
    diff_value: str | None = None
    ai_suggestion: str | None = None
    status: str
    handler: str | None = None
    handled_at: str | None = None
    created_at: str | None = None

    model_config = {"from_attributes": True}


class IssueListOut(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[IssueOut]


class IssueStatusUpdate(BaseModel):
    status: str  # 已确认/已驳回/已忽略/已修订/已关闭


class IssueStatusResult(BaseModel):
    success: bool
    id: str
    status: str
