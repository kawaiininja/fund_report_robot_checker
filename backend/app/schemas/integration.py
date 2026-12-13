"""Phase 1a Task 7: 集成网关请求/响应 Schema（外部回写与集成重跑）。"""

from typing import Any, Literal

from pydantic import BaseModel, Field


class ExternalIssuesWriteRequest(BaseModel):
    """外部回写请求 envelope（§3.4）。

    ``issues`` 保持 ``list[dict[str, Any]]``：逐条字段错误必须进入
    ``rejected[].reason="invalid_field"``，而不是触发 FastAPI 全局 422。
    """

    issue_source: Literal["huaanwork_compliance", "huaanwork_typo"]
    sync_mode: Literal["diff"] = "diff"
    scanned_section_ids: list[str] = Field(default_factory=list)
    agent_run_ref: str | None = Field(default=None, max_length=128)
    issues: list[dict[str, Any]] = Field(default_factory=list, max_length=500)


class ExternalIssuesWriteResult(BaseModel):
    created: int = 0
    updated: int = 0
    reopened: int = 0
    preserved_handled: int = 0
    eliminated: int = 0
    issues: list[dict[str, Any]] = Field(default_factory=list)
    rejected: list[dict[str, Any]] = Field(default_factory=list)


class IntegrationAuditRequest(BaseModel):
    """集成重跑请求体；默认走安全 Scoped Diff，``force_rerun=true`` 仅限 rule_admin+。"""

    force_rerun: bool = False
