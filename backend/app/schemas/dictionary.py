"""字典管理 Schemas"""

import uuid
from datetime import datetime
from pydantic import BaseModel, field_validator


class DictionaryItem(BaseModel):
    """字典项 —— 用于响应"""
    id: uuid.UUID
    dict_type: str
    code: str
    label: str
    sort_order: int
    is_active: bool
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = {"from_attributes": True}


class DictionaryCreate(BaseModel):
    """新增字典项"""
    dict_type: str
    code: str
    label: str
    sort_order: int = 0
    is_active: bool = True

    @field_validator("dict_type")
    @classmethod
    def validate_dict_type(cls, v: str) -> str:
        v = v.strip()
        if v not in ("role", "data_scope"):
            raise ValueError("dict_type 只能为 'role' 或 'data_scope'")
        return v

    @field_validator("code")
    @classmethod
    def validate_code(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("编码不能为空")
        if len(v) > 64:
            raise ValueError("编码长度不能超过 64 个字符")
        return v

    @field_validator("label")
    @classmethod
    def validate_label(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("标签不能为空")
        if len(v) > 64:
            raise ValueError("标签长度不能超过 64 个字符")
        return v


class DictionaryUpdate(BaseModel):
    """编辑字典项 —— 所有字段可选"""
    code: str | None = None
    label: str | None = None
    sort_order: int | None = None
    is_active: bool | None = None

    @field_validator("code")
    @classmethod
    def validate_code(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("编码不能为空")
        if len(v) > 64:
            raise ValueError("编码长度不能超过 64 个字符")
        return v

    @field_validator("label")
    @classmethod
    def validate_label(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("标签不能为空")
        if len(v) > 64:
            raise ValueError("标签长度不能超过 64 个字符")
        return v
