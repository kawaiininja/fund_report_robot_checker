"""Scoped API Key 签发 Schemas。

`expires_in_days` 使用 `StrictInt`：Pydantic v2 的松散 `int` 会把 JSON `true`
静默强转为 `1`，必须在 Schema 层拒绝 bool。
"""

import uuid

from pydantic import BaseModel, Field, StrictInt, field_validator


class _ApiKeyCreateBase(BaseModel):
    name: str = Field(min_length=1, max_length=80)

    @field_validator("name")
    @classmethod
    def reject_blank_name(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("name 不能为空白")
        return value


class ApiKeyAdminCreateRequest(_ApiKeyCreateBase):
    """管理员签发 —— 缺省 90 天，显式 null 表示永不过期，其余 1..365。"""

    user_id: uuid.UUID
    scopes: list[str]
    expires_in_days: StrictInt | None = Field(default=90, ge=1, le=365)


class ApiKeySelfServiceCreateRequest(_ApiKeyCreateBase):
    """受限自助签发 —— 必填 1..90 天，Scope 另行限制为 SELF_SERVICE_SCOPES。"""

    scopes: list[str]
    expires_in_days: StrictInt = Field(ge=1, le=90)
