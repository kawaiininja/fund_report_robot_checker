"""Phase 1a Task 7: 集成网关请求/响应 Schema（外部回写与集成重跑）。

Phase 1b Task 1 追加端点 #4 任务状态结果 DTO。
"""

from typing import Any, Literal

from pydantic import BaseModel, Field


class IntegrationTaskStatusResult(BaseModel):
    """端点 #4 任务状态结果（Redis 优先，AuditSession 持久化降级）。

    字段契约见设计 §3.3：#4 `{task_id, report_id, state, current_stage,
    progress_pct, issues_found, error, poll_hint_sec}`。
    """

    task_id: str
    report_id: str
    state: str
    current_stage: str | None = None
    progress_pct: int
    issues_found: int = 0
    error: str | None = None
    poll_hint_sec: int = 2


class ExternalIssuesWriteRequest(BaseModel):
    """外部回写请求 envelope（§3.4）。

    ``issues`` 保持 ``list[dict[str, Any]]``：逐条字段错误必须进入
    ``rejected[].reason="invalid_field"``，而不是触发 FastAPI 全局 422。
    """

    issue_source: Literal["huaanwork_compliance", "huaanwork_typo"]
    sync_mode: Literal["diff"] = "diff"
    scanned_section_ids: list[str] = Field(default_factory=list, max_length=500)
    agent_run_ref: str | None = Field(default=None, max_length=128)
    issues: list[dict[str, Any]] = Field(default_factory=list, max_length=500)


class ExternalIssuesWriteResult(BaseModel):
    created: int = 0
    updated: int = 0
    reopened: int = 0
    preserved_handled: int = 0
    preserved_stale: int = 0
    eliminated: int = 0
    issues: list[dict[str, Any]] = Field(default_factory=list)
    rejected: list[dict[str, Any]] = Field(default_factory=list)
    truncated: bool = False


class IntegrationAuditRequest(BaseModel):
    """集成重跑请求体；默认走安全 Scoped Diff，``force_rerun=true`` 仅限 rule_admin+。"""

    force_rerun: bool = False
