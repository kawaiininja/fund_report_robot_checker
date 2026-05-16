"""审核任务相关 Pydantic 响应模型"""

from typing import List, Optional, Any
from pydantic import BaseModel


class AuditTaskItem(BaseModel):
    id: str
    task_type: str
    source_id: str
    doc_type: str
    title: str
    status: str
    audit_summary: Optional[Any] = None
    created_at: Optional[str] = None
    fund_name: str = ""
    report_type: str = ""


class AuditTaskListResponse(BaseModel):
    items: List[AuditTaskItem]
    total: int
    page: int
    page_size: int
    total_pages: int


class AuditTaskDetailResponse(BaseModel):
    id: str
    task_type: str
    source_id: str
    doc_type: str
    title: str
    status: str
    file_url: Optional[str] = None
    parsed_structure: Optional[Any] = None
    audit_summary: Optional[Any] = None
    created_at: Optional[str] = None


class TaskContentReportResponse(BaseModel):
    type: str
    content: Any


class TaskContentWordResponse(BaseModel):
    type: str
    title: str
    html: str
    sections: Optional[Any] = None


class TaskIssueItem(BaseModel):
    id: str
    severity: str
    section: Optional[str] = None
    title: str
    description: Optional[str] = None
    status: str
    issue_source: Optional[str] = None
    element_type: Optional[str] = None
    highlight_pos: Optional[Any] = None
    created_at: Optional[str] = None


class TaskIssuesResponse(BaseModel):
    items: List[TaskIssueItem]
    total: int
