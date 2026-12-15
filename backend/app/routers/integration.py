"""精简版集成网关（Phase 1a 最小切片 + Phase 1b 扩展）。

Phase 1a Task 6：health；Task 7：外部回写端点 #11 与集成重跑端点 #3。
Phase 1b Task 1：端点 #4 任务状态；Task 2：端点 #2 幂等上传并异步审核；
Task 3：端点 #5 报告列表与 #6 报告摘要；Task 4：端点 #7 章节目录/正文、
#8 问题查询与 #9 UFA 汇总；Task 5：扩展 health（#1）并新增 #10 证据包、
#12 每日简报与 #13 confirmed 记忆导出。禁止再注册第二条 health。
Phase 1b Task 6：端点 #3 的重跑实现抽取到 `integration_service.trigger_audit()`
（与 MCP `trigger_audit` 共用），本路由仅保留依赖与统一包络。
"""

from typing import Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Query,
    Request,
    UploadFile,
)
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..core.data_access import require_report_access
from ..core.database import get_db
from ..core.security import require_scope
from ..models.models import User
from ..schemas.integration import ExternalIssuesWriteRequest, IntegrationAuditRequest
from ..services.external_issue_writer import ConcurrentWriteError, write_external_issues
from ..services.integration_http import IntegrationAPIRoute, integration_error, integration_ok
from ..services.integration_service import (
    build_integration_health,
    export_confirmed_memories_page,
    get_daily_brief,
    get_evidence_pack,
    get_report_summary,
    get_sections,
    get_task_status,
    get_ufa_summary,
    list_reports,
    query_issues,
    trigger_audit,
    upload_and_audit,
)
from .tasks import fail_task, init_task

router = APIRouter(prefix="/v1/integration", route_class=IntegrationAPIRoute)


class EvidencePackRequest(BaseModel):
    """端点 #10 请求体：`issue_id` 与 `rule_code` 至少提供一个（同空 422 INVALID_REQUEST）。"""

    report_id: str
    issue_id: str | None = None
    rule_code: str | None = None


@router.get("/health")
async def integration_health(
    _current_user: User = Depends(require_scope("metrics:read")),
    db: Session = Depends(get_db),
):
    """端点 #1：健康检查（llm_mode + UFA 规则数/修订号 + 禁用词 + 扫描器状态）。"""
    return integration_ok(build_integration_health(db))


@router.get("/tasks/{task_id}")
async def integration_task_status(
    task_id: str,
    current_user: User = Depends(require_scope("reports:read")),
    db: Session = Depends(get_db),
):
    """端点 #4：任务状态（Redis 优先，键缺失降级 AuditSession 持久化推导）。"""
    return integration_ok(get_task_status(db, current_user, task_id))


@router.post("/reports/upload-and-audit")
async def integration_upload_and_audit(
    file: UploadFile = File(...),
    idempotency_key: str | None = Form(None),
    fund_code: str | None = Form(None),
    report_type: str | None = Form(None),
    period_end: str | None = Form(None),
    current_user: User = Depends(require_scope("reports:audit")),
    db: Session = Depends(get_db),
):
    """端点 #2：数据库幂等上传并触发真实异步提取 + 审核。

    必须 async def：调度协程（单飞/无 key 提取）要挂在运行中的事件循环上，
    禁止 asyncio.to_thread。
    """
    result = await upload_and_audit(
        db,
        current_user,
        upload=file,
        idempotency_key=idempotency_key,
        fund_code=fund_code,
        report_type=report_type,
        period_end=period_end,
    )
    return integration_ok(result)


@router.get("/reports")
async def integration_list_reports(
    fund_code: str | None = None,
    report_type: str | None = None,
    period: str | None = None,
    status: str | None = None,
    issue_level: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    cursor: str | None = None,
    current_user: User = Depends(require_scope("reports:read")),
    db: Session = Depends(get_db),
):
    """端点 #5：报告列表（实时基金白名单 + 复合游标 + 24 KiB 包络守卫）。

    白名单外过滤为空列表 200；游标解析失败为 422 `INVALID_CURSOR`。
    """
    return integration_ok(
        list_reports(
            db,
            current_user,
            fund_code=fund_code,
            report_type=report_type,
            period=period,
            status=status,
            issue_level=issue_level,
            limit=limit,
            cursor=cursor,
        )
    )


@router.get("/reports/{report_id}/summary")
async def integration_report_summary(
    report_id: str,
    current_user: User = Depends(require_scope("reports:read")),
    db: Session = Depends(get_db),
):
    """端点 #6：报告摘要（报告级 403 先于一切；来源×严重度聚合 + UFA 章节摘要）。"""
    return integration_ok(get_report_summary(db, current_user, report_id))


@router.get("/reports/{report_id}/sections")
async def integration_report_sections(
    report_id: str,
    mode: Literal["toc", "content"] = "toc",
    section_ids: str | None = None,
    offset: int = Query(0, ge=0),
    current_user: User = Depends(require_scope("reports:read")),
    db: Session = Depends(get_db),
):
    """端点 #7：章节目录（mode=toc）或 24 KiB 分页正文（mode=content）。"""
    return integration_ok(
        get_sections(
            db,
            current_user,
            report_id,
            mode=mode,
            section_ids=section_ids,
            offset=offset,
        )
    )


@router.get("/reports/{report_id}/issues")
async def integration_report_issues(
    report_id: str,
    severity: str | None = None,
    issue_source: str | None = None,
    status: str | None = None,
    section: str | None = None,
    limit: int = Query(20, ge=1, le=100),
    cursor: str | None = None,
    current_user: User = Depends(require_scope("reports:read")),
    db: Session = Depends(get_db),
):
    """端点 #8：问题列表（复合游标 + 深链接；报告级 403 先于过滤）。"""
    return integration_ok(
        query_issues(
            db,
            current_user,
            report_id,
            severity=severity,
            issue_source=issue_source,
            status=status,
            section=section,
            limit=limit,
            cursor=cursor,
        )
    )


@router.get("/reports/{report_id}/ufa-summary")
async def integration_report_ufa_summary(
    report_id: str,
    current_user: User = Depends(require_scope("reports:read")),
    db: Session = Depends(get_db),
):
    """端点 #9：UFA 汇总（最新一次提取运行；Top 失败规则与章节归因）。"""
    return integration_ok(get_ufa_summary(db, current_user, report_id))


@router.post("/reports/{report_id}/external-issues")
async def integration_write_external_issues(
    report_id: str,
    payload: ExternalIssuesWriteRequest,
    request: Request,
    current_user: User = Depends(require_scope("issues:write_external")),
    db: Session = Depends(get_db),
):
    """端点 #11：外部问题回写（Quote Gate + 并发锁 + Per-source Scoped Diff）。"""
    report = require_report_access(db, current_user, report_id)
    api_key = getattr(request.state, "api_key", None)
    try:
        result = write_external_issues(
            db,
            report=report,
            user=current_user,
            api_key=api_key,
            req=payload,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
    except ConcurrentWriteError:
        return integration_error(409, "CONCURRENT_WRITE", "相同报告与来源正在回写，请稍后重试")
    return integration_ok(result.model_dump())


@router.post("/reports/{report_id}/audit")
async def integration_trigger_audit(
    report_id: str,
    request: Request,
    body: IntegrationAuditRequest | None = None,
    current_user: User = Depends(require_scope("reports:audit")),
    db: Session = Depends(get_db),
):
    """端点 #3：触发重跑纯规则审核（默认 Scoped Diff，force_rerun 仅限 rule_admin+）。

    重跑逻辑位于 `integration_service.trigger_audit()`（与 MCP `trigger_audit`
    共用）；模块级 `init_task` / `fail_task` 引用透传给服务，保留既有测试
    对 `app.routers.integration.init_task` / `fail_task` 的 monkeypatch 锚点。
    """
    result = trigger_audit(
        db,
        current_user,
        report_id,
        force_rerun=bool(body and body.force_rerun),
        api_key=getattr(request.state, "api_key", None),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        init_task_fn=init_task,
        fail_task_fn=fail_task,
    )
    return integration_ok(result)


@router.post("/evidence-pack")
async def integration_evidence_pack(
    payload: EvidencePackRequest,
    current_user: User = Depends(require_scope("evidence:read")),
    db: Session = Depends(get_db),
):
    """端点 #10：确定性证据包（报告级 403 先于入参校验；24 KiB 包络守卫）。"""
    return integration_ok(
        get_evidence_pack(
            db,
            current_user,
            report_id=payload.report_id,
            issue_id=payload.issue_id,
            rule_code=payload.rule_code,
        )
    )


@router.get("/brief/daily")
async def integration_daily_brief(
    current_user: User = Depends(require_scope("metrics:read")),
    db: Session = Depends(get_db),
):
    """端点 #12：每日简报（披露窗口进度 + 近 3 工作日 + 高危 Top 10 + 扫描器）。"""
    return integration_ok(get_daily_brief(db, current_user))


@router.get("/memory/export")
async def integration_memory_export(
    limit: int = Query(20, ge=1, le=100),
    cursor: str | None = None,
    _current_user: User = Depends(require_scope("memory:read")),
):
    """端点 #13：只读分页导出 confirmed 工作记忆（24 KiB 包络；`memory:read` 仅 rule_admin+）。"""
    return integration_ok(export_confirmed_memories_page(limit=limit, cursor=cursor))
