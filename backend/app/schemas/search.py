"""全局搜索相关响应模型"""

from typing import Optional, List
from pydantic import BaseModel


class SearchResultItem(BaseModel):
    id: str
    title: str
    subtitle: str
    type: str
    code: Optional[str] = None
    fund_id: Optional[str] = None
    report_id: Optional[str] = None
    severity: Optional[str] = None
    doc_type: Optional[str] = None


class SearchResponse(BaseModel):
    query: str
    total: int
    results: dict = {}
