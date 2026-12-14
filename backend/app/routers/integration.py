"""精简版集成网关（Phase 1a 最小切片 + Phase 1b 扩展）。

Phase 1a Task 6：health；Task 7：外部回写端点 #11 与集成重跑端点 #3。
Phase 1b Task 1：端点 #4 任务状态；Task 2：端点 #2 幂等上传并异步审核；
Task 3：端点 #5 报告列表与 #6 报告摘要；Task 4：端点 #7 章节目录/正文、
#8 问题查询与 #9 UFA 汇总；Task 5：扩展 health（#1）并新增 #10 证据包、
#12 每日简报与 #13 confirmed 记忆导出。禁止再注册第二条 health。
"""

import logging
from typing import Literal

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    Request,
    UploadFile,
)
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..core.data_access import require_report_access
from ..core.database import get_db
from ..core.security import assert_force_rerun_allowed, require_scope
from ..models.models import AuditSession, User
from ..schemas.integration import ExternalIssuesWriteRequest, IntegrationAuditRequest
from ..services import audit_pipeline
from ..services.audit_logger import log_action
from ..services.external_issue_writer import ConcurrentWriteError, write_external_issues
from ..services.integration_http import IntegrationAPIRoute, integration_error, integration_ok
from ..services.integration_service import (
    build_integration_health,
    get_daily_brief,
    get_evidence_pack,
    get_report_summary,
    get_sections,
    get_task_status,
    get_ufa_summary,
    list_reports,
    query_issues,
    upload_and_audit,
)
from ..services.memory_service import export_confirmed_memories
from .tasks import fail_task, init_task

logger = logging.getLogger(__name__)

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
    """端点 #3：触发重跑纯规则审核（默认 Scoped Diff，force_rerun 仅限 rule_admin+）。"""
    force_rerun = bool(body and body.force_rerun)

    # 破坏性 replace 重跑仅限 rule_admin 及以上（level >= 3）
    assert_force_rerun_allowed(current_user, force_rerun)
    report = require_report_access(db, current_user, report_id)

    # 延续 /api/reports/{id}/audit 的冲突保护
    if report.status == "审核中" and not force_rerun:
        raise HTTPException(
            status_code=409,
            detail={"code": "AUDIT_IN_PROGRESS", "message": "审核正在进行中"},
        )

    api_key = getattr(request.state, "api_key", None)
    session = AuditSession(report_id=report.id, operator=current_user.id)
    db.add(session)
    db.flush()
    # task_id 与 AuditSession 主键绑定（Phase 1b 降级查询同一主键）
    task_id = str(session.id)

    report.status = "审核中"
    log_action(
        db,
        user_id=current_user.id,
        action="trigger_audit",
        target_type="report",
        target_id=str(report.id),
        new_value={
            "key_prefix": api_key.key_prefix if api_key is not None else None,
            "force_rerun": force_rerun,
        },
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
    )
    db.commit()

    # best-effort：Redis 暂不可用时不得在已置「审核中」后返回 500 卡死报告；
    # pipeline 入口会以自己的 init_task(report_id=...) 兜底补写任务归属。
    try:
        init_task(task_id, report_id=str(report.id))
    except Exception:  # noqa: BLE001 — Redis 故障仅告警
        logger.warning(
            "集成重跑 init_task 失败（Redis 暂不可用），由 pipeline 兜底 task_id=%s",
            task_id, exc_info=True,
        )

    # 调度失败不得把报告卡死在「审核中」：best-effort 写任务失败状态后回退待审核，
    # 再抛 500 由 IntegrationAPIRoute 包装为 SCHEDULE_FAILED 包络。
    try:
        audit_pipeline.schedule_audit_pipeline(
            task_id=task_id,
            report_id=str(report.id),
            session_id=task_id,
            force_rerun=force_rerun,
        )
    except Exception as e:  # noqa: BLE001 — 任何调度异常都必须回退状态
        logger.error(
            "集成重跑调度失败，回退报告状态 task_id=%s report_id=%s",
            task_id, report.id, exc_info=True,
        )
        try:
            fail_task(task_id, str(e))
        except Exception:  # noqa: BLE001 — Redis 故障仅告警
            logger.warning(
                "集成重跑 fail_task 写入失败（Redis 暂不可用）task_id=%s",
                task_id, exc_info=True,
            )
        report.status = "待审核"
        db.delete(session)
        db.commit()
        raise HTTPException(
            status_code=500,
            detail={"code": "SCHEDULE_FAILED", "message": "审核任务调度失败"},
        ) from e
    return integration_ok(
        {"report_id": str(report.id), "task_id": task_id, "state": "审核中"}
    )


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
    _current_user: User = Depends(require_scope("memory:read")),
):
    """端点 #13：只读导出 confirmed 工作记忆（`memory:read` 仅 rule_admin+）。"""
    return integration_ok(export_confirmed_memories())
