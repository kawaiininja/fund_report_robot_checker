"""Channel L 技能治理 API Schemas —— 全链路 snake_case（前端 camelCase 映射在 Task 11）"""

import uuid

from pydantic import BaseModel, ConfigDict


# ---- 请求 ----


class SkillCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    slug: str
    name: str
    mode: str
    description: str = ""
    system_prompt: str = ""
    user_prompt_template: str = ""
    config: dict = {}
    title: str | None = None
    changelog: str | None = None


class SkillPatch(BaseModel):
    """技能级编辑：name/description/archive；mode 技能级固定不可变（extra=forbid 拒绝）。

    archived 为单向操作（spec §3.4 归档终态）：true 置为归档，false 忽略。
    """

    model_config = ConfigDict(extra="forbid")

    name: str | None = None
    description: str | None = None
    archived: bool | None = None


class VersionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    system_prompt: str = ""
    user_prompt_template: str = ""
    config: dict = {}
    changelog: str | None = None


class VersionPatch(BaseModel):
    """版本内容编辑：仅 draft 状态可改（service 层强制，非 draft → 409）。"""

    model_config = ConfigDict(extra="forbid")

    title: str | None = None
    system_prompt: str | None = None
    user_prompt_template: str | None = None
    config: dict | None = None
    changelog: str | None = None


class RollbackRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    target_version_id: uuid.UUID


# ---- 响应 ----


class SkillOut(BaseModel):
    id: str
    slug: str
    name: str
    description: str
    mode: str
    status: str
    published_version_id: str | None = None
    created_at: str | None = None
    updated_at: str | None = None


class SkillListOut(BaseModel):
    total: int
    items: list[SkillOut]


class VersionOut(BaseModel):
    id: str
    skill_id: str
    version: int
    state: str
    title: str
    system_prompt: str
    user_prompt_template: str
    config: dict
    changelog: str | None = None
    published_at: str | None = None
    created_at: str | None = None
