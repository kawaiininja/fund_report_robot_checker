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
    issue_source: str | None = None
    element_type: str | None = None

    model_config = {"from_attributes": True}

    @classmethod
    def from_orm_issue(cls, item) -> "IssueOut":
        """ORM 对象 → 输出 DTO（统一映射，避免多处重复定义）"""
        return cls(
            id=str(item.id),
            report_id=str(item.report_id),
            severity=item.severity,
            section=item.section,
            section_title=item.section_title or item.section,
            title=item.title,
            description=item.description,
            rule_id=str(item.rule_id) if item.rule_id else None,
            highlight_pos=item.highlight_pos,
            diff_value=item.diff_value,
            ai_suggestion=item.ai_suggestion,
            status=item.status,
            handler=str(item.handler) if item.handler else None,
            handled_at=item.handled_at.isoformat() if item.handled_at else None,
            created_at=item.created_at.isoformat() if item.created_at else None,
            issue_source=item.issue_source,
            element_type=item.element_type,
        )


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
