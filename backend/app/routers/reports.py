"""报告路由"""

import os
import re
import io
import csv
import uuid
import logging
from datetime import datetime, timezone
from pathlib import Path
from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Query, UploadFile, File, Request
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import or_, case, func as sa_func
from sqlalchemy.orm import Session, joinedload, defer
from pydantic import BaseModel as _PydBaseModel

from ..core.config import settings
from ..core.data_access import (
    allowed_fund_codes_for,
    filter_reports_query,
    require_fund_code_access,
    require_report_access,
)
from ..core.database import get_db
from ..core.llm_client import assert_llm_mode_allowed
from ..core.rbac import ROLE_HIERARCHY
from ..core.security import get_current_user, require_role
from ..models.models import (
    Report, AuditIssue, Fund, AuditSession, Rule, User,
    UFAExtractionRun, UFAReconciliationRun, UFAReconciliationResult, UFAFieldValue,
)
from ..schemas.report import AuditRequest, ReportOut, ReportListOut, ReportContentOut, CurrentAuditingOut
from ..schemas.issue import IssueOut, IssueListOut
from ..routers.tasks import update_task_progress, complete_task, fail_task, init_task
from ..services import integration_idempotency
from ..services.audit_logger import log_action
from ..services.audit_pipeline import run_audit_pipeline
from ..services.export import (
    count_issues as _count_issues,
    batch_count_issues as _batch_count_issues,
    reports_csv_stream as _reports_csv_stream,
)
from ..services.report_cleanup import (
    clear_all_reports_and_issues as _clear_all_reports_and_issues,
    delete_single_report as _delete_single_report,
)
from ..services.report_helpers import (
    REPORT_TYPE_GROUPS,  # re-export：定义已移至 services 层供集成网关共用
    make_download_url as _make_download_url,
    parse_upload_filename as _parse_upload_filename,
    report_to_out as _report_to_out,
    validate_upload_report_type as _validate_upload_report_type,
)
from ..utils.filename_parser import extract_html_section

logger = logging.getLogger(__name__)

router = APIRouter()

_issue_to_out = IssueOut.from_orm_issue


# ---- Endpoints ----


@router.delete("/reports/clear-all")
async def clear_all_reports_and_issues(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """清空报告中心和审核工作台的全部文档数据（仅 admin）。"""
    return _clear_all_reports_and_issues(
        db,
        current_user,
        ip_address=request.client.host if request else None,
    )


@router.delete("/reports/{report_id}")
async def delete_report(
    report_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "reviewer")),
):
    """删除单个报告及其关联的审核数据（admin / reviewer）。

    仅删除数据库记录和审核产物（问题、提取数据、UFA稽核结果等），
    不删除原始上传文件。
    """
    return _delete_single_report(
        db,
        report_id,
        current_user,
        ip_address=request.client.host if request else None,
    )


# 报告类型筛选分组 `REPORT_TYPE_GROUPS` 已移至 `services/report_helpers.py`，
# 本模块通过上方 import 保留同名 re-export（外部 `from app.routers.reports import
# REPORT_TYPE_GROUPS` 继续可用）。


@router.get("/reports", response_model=ReportListOut)
async def list_reports(
    status: str | None = None,
    fund_id: str | None = None,
    fund_code: str | None = None,
    report_type: str | None = None,
    fund_type: str | None = None,
    issue_level: str | None = None,
    period: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取报告列表（分页 + 筛选）

    status 支持单值或逗号分隔多值，例如 ``审核中`` 或 ``待提取,待审核,审核中``。
    """
    query = db.query(Report).options(joinedload(Report.fund))
    if status:
        statuses = [s.strip() for s in status.split(",") if s.strip()]
        if len(statuses) == 1:
            query = query.filter(Report.status == statuses[0])
        elif statuses:
            query = query.filter(Report.status.in_(statuses))
    if fund_id:
        query = query.filter(Report.fund_id == fund_id)
    if report_type:
        group = REPORT_TYPE_GROUPS.get(report_type, [report_type])
        query = query.filter(Report.report_type.in_(group))
    if period:
        if re.fullmatch(r"\d{4}", period):
            # 年份筛选：匹配 period_end 落在该年的所有报告
            query = query.filter(sa_func.extract("year", Report.period_end) == int(period))
        else:
            try:
                # 兼容精确日期格式（YYYY-MM-DD）
                period_date = datetime.strptime(period, "%Y-%m-%d").date()
                query = query.filter(Report.period_end == period_date)
            except ValueError:
                pass  # 非法格式忽略该条件

    # Fund 相关条件统一一次 join：fund_code 模糊 / fund_type 等值 / 数据权限白名单
    codes = allowed_fund_codes_for(current_user)
    if fund_code or fund_type or codes is not None:
        query = query.join(Fund, Report.fund_id == Fund.id)
        if fund_code:
            like = f"%{fund_code}%"
            query = query.filter(or_(Fund.code.ilike(like), Fund.name.ilike(like)))
        if fund_type:
            query = query.filter(Fund.type == fund_type)
        if codes is not None:
            if not codes:
                query = query.filter(False)
            else:
                query = query.filter(Fund.code.in_(codes))

    # 问题等级筛选：按报告的最高问题严重度（danger>warning>info>无问题）
    if issue_level in ("danger", "warning", "info", "none"):
        sev_rank = case(
            (AuditIssue.severity == "danger", 3),
            (AuditIssue.severity == "warning", 2),
            (AuditIssue.severity == "info", 1),
            else_=0,
        )
        max_sev_subq = (
            db.query(
                AuditIssue.report_id.label("rid"),
                sa_func.max(sev_rank).label("max_rank"),
            )
            .group_by(AuditIssue.report_id)
            .subquery()
        )
        query = query.outerjoin(max_sev_subq, Report.id == max_sev_subq.c.rid)
        if issue_level == "none":
            query = query.filter(or_(max_sev_subq.c.rid.is_(None), max_sev_subq.c.max_rank == 0))
        else:
            rank_map = {"danger": 3, "warning": 2, "info": 1}
            query = query.filter(max_sev_subq.c.max_rank == rank_map[issue_level])

    total = query.count()
    items = query.order_by(Report.created_at.desc()).offset((page - 1) * page_size).limit(page_size).all()

    counts_map = _batch_count_issues([r.id for r in items], db)
    result = [_report_to_out(r, counts_map.get(str(r.id))) for r in items]

    return ReportListOut(total=total, page=page, page_size=page_size, items=result)


# ---- 报告导出 ----

@router.get("/reports/export")
async def export_reports(
    status: str | None = None,
    fund_code: str | None = None,
    format: str = Query("csv", pattern="^(csv|xlsx)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """导出报告列表（当前仅支持 CSV）"""
    query = db.query(Report).options(joinedload(Report.fund), defer(Report.parsed_structure), defer(Report.raw_text), defer(Report.content_html))
    if status:
        query = query.filter(Report.status == status)
    if fund_code:
        like = f"%{fund_code}%"
        query = query.join(Fund, Report.fund_id == Fund.id).filter(
            or_(Fund.code.ilike(like), Fund.name.ilike(like))
        )
        codes = allowed_fund_codes_for(current_user)
        if codes is not None:
            if not codes:
                query = query.filter(False)
            else:
                query = query.filter(Fund.code.in_(codes))
    else:
        query = filter_reports_query(query, current_user)
    query = query.order_by(Report.created_at.desc()).limit(10000)
    fname = f"reports_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    return StreamingResponse(
        _reports_csv_stream(query, db),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={fname}"},
    )


class _BatchExportIn(_PydBaseModel):
    tab: str | None = "periodic"
    ids: list[str] | None = None
    format: str | None = "csv"


@router.post("/reports/batch-export")
async def batch_export(
    body: _BatchExportIn,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """批量导出选中报告的文档列表信息（当前仅支持 CSV）"""
    if (body.tab or "periodic") != "periodic":
        empty_buf = io.StringIO()
        empty_buf.write("\ufeff")
        csv.writer(empty_buf).writerow(["id", "name", "updated_at"])
        return StreamingResponse(
            iter([empty_buf.getvalue().encode("utf-8")]),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": "attachment; filename=docs_export.csv"},
        )
    query = db.query(Report).options(joinedload(Report.fund), defer(Report.parsed_structure), defer(Report.raw_text), defer(Report.content_html))
    if body.ids:
        query = query.filter(Report.id.in_(body.ids))
    query = filter_reports_query(query, current_user)
    query = query.order_by(Report.created_at.desc()).limit(10000)
    fname = f"docs_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    return StreamingResponse(
        _reports_csv_stream(query, db),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={fname}"},
    )


@router.get("/reports/current-auditing", response_model=CurrentAuditingOut)
async def get_current_auditing_report(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取当前应进入工作台的报告：权限内最早的待复核报告。

    不回退到审核中；返回待复核/审核中数量。"""
    base_query = filter_reports_query(db.query(Report), current_user)
    in_progress_count = base_query.filter(Report.status == "审核中").count()
    pending_review_count = base_query.filter(Report.status == "待复核").count()

    r = (
        base_query.filter(Report.status == "待复核")
        .order_by(Report.created_at.asc())
        .first()
    )

    return CurrentAuditingOut(
        report_id=str(r.id) if r else None,
        in_progress_count=in_progress_count,
        pending_review_count=pending_review_count,
    )


@router.get("/reports/period-years")
async def list_period_years(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """返回库中实际存在的报告期年份（倒序去重），供报告期筛选动态生成选项。

    受数据权限约束：受限用户仅返回其可见基金的年份。
    """
    query = db.query(sa_func.extract("year", Report.period_end).label("yr"))
    codes = allowed_fund_codes_for(current_user)
    if codes is not None:
        if not codes:
            return {"years": []}
        query = query.join(Fund, Report.fund_id == Fund.id).filter(Fund.code.in_(codes))
    years = sorted({int(r.yr) for r in query.distinct().all() if r.yr is not None}, reverse=True)
    return {"years": years}


@router.get("/reports/{report_id}", response_model=ReportOut)
async def get_report(
    report_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取报告元数据 + 文档树"""
    r = require_report_access(db, current_user, report_id)

    issue_counts = _count_issues(r.id, db)
    session = (
        db.query(AuditSession)
        .filter(AuditSession.report_id == r.id)
        .order_by(AuditSession.started_at.desc())
        .first()
    )
    verdict = session.robot_verdict if session else None
    return _report_to_out(r, issue_counts, audit_verdict=verdict)


@router.get("/reports/{report_id}/content", response_model=ReportContentOut)
async def get_report_content(
    report_id: str,
    section_id: str | None = None,
    highlight_issues: bool = True,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取报告正文 HTML（含高亮标记）"""
    r = require_report_access(db, current_user, report_id)
    if not r.parsed_structure:
        raise HTTPException(status_code=409, detail={"code": "REPORT_NOT_PARSED", "message": "报告尚未完成解析"})

    # 优先从独立列读取（H-5），回退到 parsed_structure 兼容旧数据
    content_html = r.content_html or r.parsed_structure.get("content_html", "")
    total_sections = len(r.parsed_structure.get("document_tree", []))
    total_chars = r.parsed_structure.get("total_chars", len(content_html))

    # H-5 修复：如果指定了 section_id，仅返回该章节的正文内容 HTML 片段
    if section_id:
        content_html = extract_html_section(content_html, section_id)

    return ReportContentOut(
        report_id=str(r.id),
        section_id=section_id,
        content_html=content_html,
        total_sections=total_sections,
        total_chars=total_chars,
    )


@router.get("/reports/{report_id}/issues", response_model=IssueListOut)
async def get_report_issues(
    report_id: str,
    severity: str | None = None,
    status: str | None = None,
    section_id: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取报告的审核问题列表"""
    require_report_access(db, current_user, report_id)
    query = db.query(AuditIssue).filter(AuditIssue.report_id == report_id)
    if severity:
        query = query.filter(AuditIssue.severity == severity)
    if status:
        query = query.filter(AuditIssue.status == status)
    if section_id:
        query = query.filter(AuditIssue.section == section_id)

    total = query.count()
    items = query.offset((page - 1) * page_size).limit(page_size).all()

    return IssueListOut(
        total=total,
        page=page,
        page_size=page_size,
        items=[_issue_to_out(item) for item in items],
    )


@router.get("/reports/{report_id}/ufa-summary")
async def get_report_ufa_summary(
    report_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """Channel U 数据稽核摘要（提取字段数 + 勾稽通过/失败/跳过）。"""
    report = require_report_access(db, current_user, report_id)

    extract_run = (
        db.query(UFAExtractionRun)
        .filter(UFAExtractionRun.report_id == report_id)
        .order_by(UFAExtractionRun.created_at.desc())
        .first()
    )
    if extract_run is None:
        suffix = (report.file_url or "").lower()
        channel_u_supported = suffix.endswith(".docx") or suffix.endswith(".doc")
        return {
            "available": False,
            "channel_u_supported": channel_u_supported,
            "message": "暂无 Channel U 提取记录" if channel_u_supported else "PDF 报告不支持 Excel 驱动数据稽核（Channel U）",
        }

    field_count = db.query(UFAFieldValue).filter(UFAFieldValue.run_id == extract_run.id).count()
    recon_runs = db.query(UFAReconciliationRun).filter(
        UFAReconciliationRun.extract_run_id == extract_run.id
    ).all()
    recon_run_ids = [row.id for row in recon_runs]

    status_counts: dict[str, int] = {}
    if recon_run_ids:
        rows = db.query(UFAReconciliationResult.status, sa_func.count()).filter(
            UFAReconciliationResult.run_id.in_(recon_run_ids)
        ).group_by(UFAReconciliationResult.status).all()
        status_counts = {status: count for status, count in rows}

    summary = extract_run.summary or {}
    rules_passed_current = sum(
        row.rules_passed or 0 for row in recon_runs if row.scope == "current"
    )
    rules_passed_cross = sum(
        row.rules_passed or 0 for row in recon_runs if row.scope == "cross"
    )

    # 通过项的章节分布：按公式左侧 token 解析 chapter + 表名
    from ..services.ufa.chapter_distribution import build_passed_chapter_distribution

    result_rows: list = []
    if recon_run_ids:
        result_rows = (
            db.query(UFAReconciliationResult)
            .filter(UFAReconciliationResult.run_id.in_(recon_run_ids))
            .all()
        )
    passed_chapter_distribution = build_passed_chapter_distribution(result_rows)

    return {
        "available": True,
        "channel_u_supported": True,
        "extract_run_id": str(extract_run.id),
        "extraction_engine": summary.get("extraction_engine", summary.get("engine", "unknown")),
        "fields_persisted": field_count,
        "rules_total": sum(row.rules_total or 0 for row in recon_runs),
        "rules_failed": sum(row.rules_failed or 0 for row in recon_runs),
        "rules_skipped": sum(row.rules_skipped or 0 for row in recon_runs),
        "rules_passed": sum(row.rules_passed or 0 for row in recon_runs),
        "rules_passed_current": rules_passed_current,
        "rules_passed_cross": rules_passed_cross,
        "passed_chapter_distribution": passed_chapter_distribution,
        "status_counts": status_counts,
        "recon_status": recon_runs[-1].status if recon_runs else None,
    }


@router.post("/reports/upload")
async def upload_report(
    file: UploadFile = File(...),
    fund_id: str | None = Form(None),
    fund_code: str | None = Form(None),
    report_type: str | None = Form(None),
    period_end: str | None = Form(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "auditor", "fund_accountant")),
):
    """上传报告文件（PDF 或 Word）并创建记录"""
    parsed = _parse_upload_filename(file.filename or "")
    if not fund_id and not fund_code:
        fund_code = parsed.get("fund_code")
    if not report_type:
        report_type = parsed.get("report_type")
    if not period_end:
        period_end = parsed.get("period_end")

    fund: Fund | None = None
    if fund_id:
        fund = db.query(Fund).filter(Fund.id == fund_id).first()
    elif fund_code:
        fund = db.query(Fund).filter(Fund.code == fund_code).first()
    if not fund:
        raise HTTPException(
            status_code=422,
            detail={"code": "FUND_REQUIRED", "message": "缺少有效的 fund_id/fund_code，且无法从文件名推断"},
        )
    require_fund_code_access(current_user, fund.code)
    if not report_type:
        raise HTTPException(
            status_code=422,
            detail={"code": "REPORT_TYPE_REQUIRED", "message": "缺少 report_type（annual/semi/q1-q4）"},
        )
    try:
        report_type = _validate_upload_report_type(report_type)
    except ValueError:
        raise HTTPException(
            status_code=422,
            detail={"code": "INVALID_REPORT_TYPE", "message": "不支持的 report_type"},
        ) from None
    if not period_end:
        raise HTTPException(
            status_code=422,
            detail={"code": "PERIOD_END_REQUIRED", "message": "缺少 period_end（YYYY-MM-DD）"},
        )

    if not file.filename:
        raise HTTPException(status_code=400, detail={"code": "INVALID_FILE", "message": "缺少文件名"})

    ext = file.filename.lower().rsplit(".", 1)[-1] if "." in file.filename else ""
    if ext not in ("pdf", "docx", "doc"):
        raise HTTPException(status_code=400, detail={"code": "INVALID_FILE", "message": "仅支持 PDF 和 Word（.docx）文件"})

    magic_bytes = await file.read(5)
    await file.seek(0)

    if ext == "pdf":
        if not magic_bytes.startswith(b"%PDF-"):
            raise HTTPException(
                status_code=400,
                detail={"code": "INVALID_PDF", "message": "文件内容不是有效的 PDF（魔术字节检验失败）"},
            )
    elif ext in ("docx", "doc"):
        if not magic_bytes.startswith(b"PK"):
            raise HTTPException(
                status_code=400,
                detail={"code": "INVALID_DOCX", "message": "文件内容不是有效的 Word 文档"},
            )

    from ..core.file_safety import save_upload_file, ensure_upload_root

    file_id = str(uuid.uuid4())
    stored_name = f"{file_id}.{ext}"
    dest = ensure_upload_root() / stored_name
    save_upload_file(file, dest)

    try:
        report = Report(
            fund_id=fund.id,
            report_type=report_type,
            period_end=period_end,
            version="初稿",
            file_url=f"/uploads/{stored_name}",
            status="待审核",
        )
        db.add(report)

        log_action(db, user_id=current_user.id, action="upload_report", target_type="report",
                   target_id=str(report.id), new_value={"fund_id": str(fund.id), "report_type": report_type, "file_format": ext})

        db.commit()
    except BaseException:
        db.rollback()
        try:
            dest.unlink(missing_ok=True)
        except OSError:
            pass
        raise
    db.refresh(report)

    return {
        "id": str(report.id),
        "fund_id": str(report.fund_id),
        "fund_code": fund.code,
        "report_type": report.report_type,
        "period_end": str(report.period_end),
        "file_url": _make_download_url(report.id),
        "status": report.status,
        "file_format": ext,
    }


@router.post("/reports/{report_id}/audit")
async def trigger_audit(
    report_id: str,
    background_tasks: BackgroundTasks,
    body: AuditRequest | None = None,
    request: Request = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "reviewer")),
):
    """触发审核任务（异步执行）"""
    r = require_report_access(db, current_user, report_id)

    # force_rerun 会物理删除 pipeline 旧问题，需 rule_admin 及以上（rank ≥ 3）
    if (
        body and body.force_rerun
        and ROLE_HIERARCHY.get(current_user.role, 0) < ROLE_HIERARCHY["rule_admin"]
    ):
        raise HTTPException(
            status_code=403,
            detail={"code": "FORCE_RERUN_FORBIDDEN", "message": "强制重跑需要 rule_admin 及以上权限"},
        )

    if r.status == "审核中" and not (body and body.force_rerun):
        raise HTTPException(status_code=409, detail={"code": "AUDIT_IN_PROGRESS", "message": "审核正在进行中"})

    # 报告级执行租约：与集成 #3 / 幂等单飞 / 启动恢复 / 删除共用同一把锁，
    # force_rerun 只绕过 status 门禁，绝不绕过在途执行互斥。
    lease = integration_idempotency.acquire_execution_lease(str(r.id), bind=db.get_bind())
    handed_off = False
    try:
        r.status = "审核中"
        session = AuditSession(
            report_id=r.id,
            operator=current_user.id,
        )
        db.add(session)
        db.flush()
        task_id = str(session.id)
        integration_idempotency.close_pending_idempotency_for_report(db, r.id)

        log_action(db, user_id=current_user.id, action="trigger_audit", target_type="report",
                   target_id=str(r.id), ip_address=request.client.host if request else None)

        db.commit()
        db.refresh(session)
        task_id = str(session.id)

        audit_body = body or AuditRequest()
        if background_tasks:
            background_tasks.add_task(
                integration_idempotency.run_with_report_lease, lease, run_audit_pipeline,
                task_id, report_id, task_id,
                audit_body.force_rerun, audit_body.rule_scope, audit_body.llm_review,
            )
            handed_off = True
    finally:
        if not handed_off:
            lease.release()

    return {
        "task_id": task_id,
        "report_id": str(r.id),
        "session_id": task_id,
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


@router.post("/reports/{report_id}/extract")
async def extract_report_data(
    report_id: str,
    tasks: str | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """单独触发/重新提取报告的结构化数据"""
    r = require_report_access(db, current_user, report_id)

    # 零 LLM 模式硬熔断：先于 LLM_API_KEY 判空，统一 503 ZERO_LLM_MODE_ENABLED
    assert_llm_mode_allowed()

    if not settings.LLM_API_KEY:
        raise HTTPException(status_code=503, detail={"code": "LLM_NOT_CONFIGURED", "message": "LLM API Key 未配置"})

    from ..services.extraction import (
        extract_structured_data,
        validate_extraction_data,
        enrich_sections_from_html,
    )

    raw_text = ""
    sections_dict: list[dict] = []

    # 优先从独立列读取（H-5），回退到 parsed_structure 兼容旧数据
    if r.raw_text:
        raw_text = r.raw_text
    elif r.parsed_structure:
        raw_text = r.parsed_structure.get("raw_text", "")

    # 优先复用已切分 sections（避免重解析导致 full_text 错位）
    if r.parsed_structure and isinstance(r.parsed_structure.get("sections"), list):
        sections_dict = list(r.parsed_structure["sections"])

    if not sections_dict and not raw_text and r.file_url:
        from ..core.file_safety import safe_resolve_upload_path
        try:
            file_path_obj = safe_resolve_upload_path(r.file_url)
            if file_path_obj.exists():
                from ..services.docx_parser import detect_file_type as _detect_file_type
                from ..services.parser import parse_pdf
                from ..services.preprocessor import preprocess
                from ..services.docx_preprocessor import preprocess_docx

                file_path_str = str(file_path_obj)
                file_type = _detect_file_type(file_path_str)
                if file_type == "docx":
                    structured = preprocess_docx(file_path_str, report_id=report_id)
                    raw_text = "\n".join(sec.full_text for sec in structured.sections)
                else:
                    parse_result = parse_pdf(file_path_str)
                    raw_text = parse_result["raw_text"]
                    structured = preprocess(raw_text, report_id=report_id)
                sections_dict = [s.model_dump() for s in structured.sections]
        except Exception:
            pass
    elif not sections_dict and raw_text and r.parsed_structure:
        from ..services.docx_parser import detect_file_type as _detect_file_type
        from ..services.preprocessor import preprocess
        from ..services.docx_preprocessor import preprocess_docx

        source_format = r.parsed_structure.get("source_format", "pdf")
        if source_format == "docx" and r.file_url:
            from ..core.file_safety import safe_resolve_upload_path
            try:
                file_path_obj = safe_resolve_upload_path(r.file_url)
                if file_path_obj.exists():
                    structured = preprocess_docx(str(file_path_obj), report_id=report_id)
                else:
                    structured = preprocess(raw_text, report_id=report_id)
            except Exception:
                structured = preprocess(raw_text, report_id=report_id)
        else:
            structured = preprocess(raw_text, report_id=report_id)
        sections_dict = [s.model_dump() for s in structured.sections]

    if not raw_text and not sections_dict:
        raise HTTPException(status_code=409, detail={"code": "NO_TEXT", "message": "报告无文本内容"})

    # DOCX 表格在 content_html：回填章节纯文本供 LLM 使用
    sections_dict = enrich_sections_from_html(sections_dict, r.content_html)
    if not raw_text and sections_dict:
        raw_text = "\n".join(
            (s.get("full_text") or "") for s in sections_dict[:8]
        )

    task_list = tasks.split(",") if tasks else None
    result = await extract_structured_data(
        sections=sections_dict,
        raw_text=raw_text,
        tasks=task_list,
        report_type=r.report_type,
    )

    extracted_data = result.to_parsed_structure_data()
    if extracted_data:
        from sqlalchemy.orm.attributes import flag_modified

        if not r.parsed_structure:
            r.parsed_structure = {}
        # 合并写入，避免部分任务成功时冲掉已有字段
        merged = dict(r.parsed_structure.get("extracted_data") or {})
        merged.update(extracted_data)
        r.parsed_structure["extracted_data"] = merged

        warnings = validate_extraction_data(merged)
        if warnings:
            r.parsed_structure["extraction_warnings"] = warnings

        # JSONB in-place mutation won't persist without flag_modified
        flag_modified(r, "parsed_structure")
        db.commit()
        extracted_data = merged

    return {
        "report_id": str(r.id),
        "success_count": result.success_count,
        "total_tasks": len(result.all_results),
        "total_tokens": result.total_tokens,
        "extracted_data": extracted_data,
        "warnings": validate_extraction_data(extracted_data) if extracted_data else [],
        "task_details": [
            {
                "task": t.task,
                "success": t.success,
                "error": t.error,
                "token_usage": t.token_usage,
            }
            for t in result.all_results
        ],
    }


@router.get("/reports/{report_id}/extracted-data")
async def get_extracted_data(
    report_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取报告的已提取结构化数据"""
    r = require_report_access(db, current_user, report_id)

    if not r.parsed_structure:
        return {"report_id": str(r.id), "extracted_data": None, "warnings": []}

    return {
        "report_id": str(r.id),
        "extracted_data": r.parsed_structure.get("extracted_data"),
        "warnings": r.parsed_structure.get("extraction_warnings", []),
    }


# ==================== 补齐的端点 ====================

class _SubmitReviewIn(_PydBaseModel):
    reviewer: str
    conclusion: str
    comment: str | None = None


@router.post("/reports/{report_id}/submit-review")
async def submit_review(
    report_id: str,
    body: _SubmitReviewIn,
    request: Request = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "auditor", "reviewer")),
):
    """提交报告复核"""
    r = require_report_access(db, current_user, report_id)

    if r.status != "待复核":
        raise HTTPException(
            status_code=400,
            detail={"code": "INVALID_STATUS", "message": "仅待复核状态的报告可提交复核结论"},
        )

    old_status = r.status
    r.status = "已完成"

    session = AuditSession(
        report_id=r.id,
        operator=current_user.id,
        robot_verdict=f"提交复核：{body.conclusion}" + (f"；备注：{body.comment}" if body.comment else ""),
        completed_at=datetime.now(timezone.utc),
    )
    db.add(session)

    log_action(
        db,
        user_id=current_user.id,
        action="submit_review",
        target_type="report",
        target_id=str(r.id),
        old_value={"status": old_status},
        new_value={
            "status": r.status,
            "reviewer": body.reviewer,
            "conclusion": body.conclusion,
            "comment": body.comment,
        },
        ip_address=request.client.host if request else None,
    )

    integration_idempotency.close_pending_idempotency_for_report(db, r.id)
    db.commit()
    db.refresh(session)
    return {
        "report_id": str(r.id),
        "session_id": str(session.id),
        "status": r.status,
        "submitted_at": session.completed_at.isoformat() if session.completed_at else None,
    }


@router.get("/reports/{report_id}/download")
async def download_report_file(
    report_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """下载报告原始文件（PDF 或 Word）"""
    r = require_report_access(db, current_user, report_id)
    if not r.file_url:
        raise HTTPException(status_code=404, detail={"code": "FILE_NOT_FOUND", "message": "报告未关联文件"})

    from ..core.file_safety import safe_resolve_upload_path
    try:
        file_path = safe_resolve_upload_path(r.file_url)
    except HTTPException:
        logger.warning(f"拒绝外部路径下载: report={report_id} path={r.file_url}")
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN_PATH", "message": "拒绝访问该路径"})
    if not file_path.exists():
        raise HTTPException(status_code=404, detail={"code": "FILE_NOT_FOUND", "message": "文件已丢失"})

    fund_name = (r.fund.name if r.fund else "report") or "report"
    safe_fund = re.sub(r"[\\/:*?\"<>|]", "_", fund_name)
    ext = file_path.suffix.lower()
    download_name = f"{safe_fund}_{r.report_type}_{r.period_end}{ext}"

    media_type = "application/pdf" if ext == ".pdf" else "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

    return FileResponse(
        path=str(file_path),
        media_type=media_type,
        filename=download_name,
    )
