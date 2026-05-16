"""提取规则配置相关响应模型"""

from typing import List, Optional, Any
from pydantic import BaseModel


class ExtractionProfileItem(BaseModel):
    id: str
    doc_type: str
    version: Optional[str] = None
    description: Optional[str] = None
    data_rules: Optional[List[dict]] = None
    text_sections: Optional[List[str]] = None
    classify_patterns: Optional[List[dict]] = None
    enabled: bool
    created_at: Optional[str] = None


class ExtractionProfileListResponse(BaseModel):
    items: List[ExtractionProfileItem]
    total: int


class ExtractionProfileDetailResponse(BaseModel):
    id: str
    doc_type: str
    version: Optional[str] = None
    description: Optional[str] = None
    data_rules: Optional[List[dict]] = None
    text_sections: Optional[List[str]] = None
    classify_patterns: Optional[List[dict]] = None
    enabled: bool
    created_at: Optional[str] = None


class ExtractionProfileCreateResponse(BaseModel):
    id: str
    doc_type: str
    message: str


class ExtractionProfileUpdateResponse(BaseModel):
    id: str
    message: str
