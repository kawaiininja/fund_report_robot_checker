"""规则引擎页面配置持久化 — Pydantic DTO"""

from datetime import datetime
from typing import Any
import uuid

from pydantic import BaseModel, Field


# ============================================================
# 模块注册
# ============================================================


class ModuleCreate(BaseModel):
    """新增模块请求"""
    page_key: str = Field(..., description="页面标识如 rules_engine")
    module_key: str = Field(..., description="模块标识如 classification")
    parent_key: str | None = None
    display_name: str
    icon: str | None = None
    rule_kind: str | None = None
    sort_order: int = 0
    config_schema: dict | None = None
    meta: dict | None = None


class ModuleUpdate(BaseModel):
    """更新模块请求"""
    display_name: str | None = None
    icon: str | None = None
    rule_kind: str | None = None
    sort_order: int | None = None
    is_active: bool | None = None
    config_schema: dict | None = None
    meta: dict | None = None
    version: int = Field(..., description="乐观锁版本号")


class ModuleOut(BaseModel):
    """模块输出"""
    id: uuid.UUID
    page_key: str
    module_key: str
    parent_key: str | None = None
    display_name: str
    icon: str | None = None
    rule_kind: str | None = None
    sort_order: int = 0
    is_active: bool = True
    config_schema: dict | None = None
    schema_version: int = 1
    meta: dict | None = None
    version: int = 1
    created_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = {"from_attributes": True}


class ModuleListOut(BaseModel):
    """模块列表输出"""
    page_key: str
    modules: list[ModuleOut]


class ReorderItem(BaseModel):
    """批量重排序项"""
    module_key: str
    sort_order: int


class ReorderRequest(BaseModel):
    """批量重排序请求"""
    page_key: str
    items: list[ReorderItem]


# ============================================================
# 视图状态
# ============================================================


class StateUpsert(BaseModel):
    """视图状态整文档覆盖（PUT）"""
    state_data: dict
    version: int = Field(..., description="乐观锁版本号")
    change_type: str = Field("explicit", description="explicit(显式保存)/autosave(自动保存)")


class StatePatch(BaseModel):
    """视图状态部分更新（PATCH, merge patch）"""
    state_data: dict = Field(..., description="仅发送变更字段")
    version: int = Field(..., description="乐观锁版本号")
    change_type: str = Field("explicit", description="explicit/autosave")


class StateOut(BaseModel):
    """视图状态输出"""
    id: uuid.UUID
    page_key: str
    module_key: str
    state_data: dict
    version: int = 1
    updated_at: datetime | None = None

    model_config = {"from_attributes": True}


class StateBatchOut(BaseModel):
    """批量视图状态输出"""
    page_key: str
    states: list[StateOut]


# ============================================================
# 表单草稿
# ============================================================


class DraftUpsert(BaseModel):
    """草稿保存/更新"""
    page_key: str
    module_key: str | None = None  # 由路径参数提供，body 可选
    draft_type: str = Field(..., description="new_rule/edit_rule/import_config 等")
    target_id: str | None = None
    draft_data: dict
    version: int = Field(..., description="乐观锁版本号")
    expires_at: datetime | None = None


class DraftOut(BaseModel):
    """草稿输出"""
    id: uuid.UUID
    page_key: str
    module_key: str
    draft_type: str
    target_id: uuid.UUID | None = None
    draft_data: dict
    version: int = 1
    expires_at: datetime | None = None
    updated_at: datetime | None = None

    model_config = {"from_attributes": True}


# ============================================================
# 通用
# ============================================================


class ConflictDetail(BaseModel):
    """乐观锁冲突响应"""
    code: str = "VERSION_CONFLICT"
    message: str = "状态已被其他会话修改，请刷新后重试"
    current_version: int
    your_version: int


class DeleteResult(BaseModel):
    """删除结果"""
    success: bool = True
