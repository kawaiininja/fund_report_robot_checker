"""认证相关 Schemas"""

from pydantic import BaseModel, field_validator


class LoginRequest(BaseModel):
    username: str
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class RegisterRequest(BaseModel):
    username: str
    password: str
    display_name: str | None = None
    role: str = "auditor"


class ChangePasswordRequest(BaseModel):
    old_password: str
    new_password: str

    @field_validator("new_password")
    @classmethod
    def validate_new_password(cls, v: str) -> str:
        if len(v) < 6:
            raise ValueError("新密码长度不能少于6位")
        return v


class UserUpdateRequest(BaseModel):
    """管理员编辑用户请求 —— 所有字段可选，仅更新提交的字段"""

    username: str | None = None

    @field_validator("username")
    @classmethod
    def validate_username(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("用户名不能为空")
        if len(v) < 3 or len(v) > 50:
            raise ValueError("用户名长度须为 3-50 个字符")
        return v

    display_name: str | None = None

    @field_validator("display_name")
    @classmethod
    def validate_display_name(cls, v: str | None) -> str | None:
        if v is None:
            return v
        v = v.strip()
        if not v:
            raise ValueError("姓名不能为空")
        if len(v) > 50:
            raise ValueError("姓名长度不能超过 50 个字符")
        return v

    role: str | None = None
    is_active: bool | None = None


class UserOut(BaseModel):
    id: str
    username: str
    display_name: str
    role: str
    is_active: bool = True

    model_config = {"from_attributes": True}


class TokenResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int = 900
    user: UserOut | None = None
