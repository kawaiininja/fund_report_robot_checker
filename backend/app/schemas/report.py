"""报告相关 Schemas"""

from pydantic import BaseModel


class FundOut(BaseModel):
    id: str
    code: str
    name: str
    type: str | None = None
    manager: str | None = None

    model_config = {"from_attributes": True}


class IssueSummary(BaseModel):
    danger: int = 0
    warning: int = 0
    info: int = 0
    skip: int = 0


class ReportOut(BaseModel):
    id: str
    fund: FundOut | None = None
    report_type: str
    period_end: str
    version: str
    status: str
    file_url: str | None = None
    document_tree: list = []
    issue_summary: IssueSummary = IssueSummary()
    created_at: str | None = None
    audit_verdict: str | None = None

    model_config = {"from_attributes": True}


class ReportListOut(BaseModel):
    total: int
    page: int
    page_size: int
    items: list[ReportOut]


class CurrentAuditingOut(BaseModel):
    report_id: str | None = None
    in_progress_count: int = 0
    pending_review_count: int = 0

    model_config = {"from_attributes": True}


class ReportContentOut(BaseModel):
    report_id: str
    section_id: str | None = None
    content_html: str
    total_sections: int = 0
    total_chars: int = 0


class AuditRequest(BaseModel):
    force_rerun: bool = False
    rule_scope: list[str] | None = None
    llm_review: bool = True
