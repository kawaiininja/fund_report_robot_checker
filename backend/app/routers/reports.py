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
from sqlalchemy import or_, func as sa_func
from sqlalchemy.orm import Session, joinedload, defer
from pydantic import BaseModel as _PydBaseModel

from ..core.config import settings
from ..core.database import get_db
from ..core.security import get_current_user, require_role
from ..models.models import (
    Report, AuditIssue, Fund, AuditSession, Rule, User,
    AuditTask, RobotChatMessage,
    ExtractedBasicInfo, ExtractedFinancialIndicator,
    ExtractedNavPerformance, ExtractedPortfolio, ExtractedShareChange,
)
from ..schemas.report import AuditRequest, ReportOut, ReportListOut, ReportContentOut, IssueSummary
from ..schemas.issue import IssueOut, IssueListOut
from ..routers.tasks import update_task_progress, complete_task, fail_task, init_task
from ..services.audit_logger import log_action
from ..services.audit_pipeline import run_audit_pipeline
from ..services.export import (
    count_issues as _count_issues,
    batch_count_issues as _batch_count_issues,
    reports_csv_stream as _reports_csv_stream,
)
from ..utils.filename_parser import extract_html_section

logger = logging.getLogger(__name__)

router = APIRouter()

# 文件名解析模式：{fund_code}_{report_type}_{rest}.pdf/.docx
_FILENAME_PATTERN = re.compile(
    r"^(?P<code>\d{4,8})_(?P<rtype>annual|semi|q[1-4])_(?P<rest>.*?)\.(pdf|docx)$",
    re.IGNORECASE,
)
_REPORT_TYPE_PERIOD_END = {
    "annual": "12-31",
    "semi": "06-30",
    "q1": "03-31",
    "q2": "06-30",
    "q3": "09-30",
    "q4": "12-31",
}


def _parse_upload_filename(filename: str) -> dict:
    """从上传文件名推断 fund_code/report_type/period_end"""
    if not filename:
        return {}
    m = _FILENAME_PATTERN.match(filename.strip())
    if not m:
        return {}
    rtype = m.group("rtype").lower()
    rest = m.group("rest")
    year_match = re.search(r"(20\d{2})", rest)
    year = year_match.group(1) if year_match else str(datetime.now().year)
    md = _REPORT_TYPE_PERIOD_END.get(rtype, "12-31")
    return {
        "fund_code": m.group("code"),
        "report_type": rtype,
        "period_end": f"{year}-{md}",
    }


def _make_download_url(report_id) -> str:
    """生成报告对外下载 URL，避免泄露物理路径"""
    return f"/api/reports/{report_id}/download"


def _report_to_out(r: Report, issue_counts: dict | None = None) -> ReportOut:
    """ORM 对象 → 输出 DTO"""
    fund_out = None
    if r.fund:
        fund_out = {
            "id": str(r.fund.id),
            "code": r.fund.code,
            "name": r.fund.name,
            "type": r.fund.type,
        }

    summary = IssueSummary(**issue_counts) if issue_counts else IssueSummary()

    download_url = _make_download_url(r.id) if r.file_url else None

    return ReportOut(
        id=str(r.id),
        fund=fund_out,
        report_type=r.report_type,
        period_end=str(r.period_end),
        version=r.version,
        status=r.status,
        file_url=download_url,
        document_tree=r.parsed_structure.get("document_tree", []) if r.parsed_structure else [],
        issue_summary=summary,
        created_at=r.created_at.isoformat() if r.created_at else None,
    )


_issue_to_out = IssueOut.from_orm_issue


# ---- Endpoints ----


@router.delete("/reports/clear-all")
async def clear_all_reports_and_issues(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """清空报告中心和审核工作台的全部文档数据（仅 admin）

    在单个事务中原子性删除：审核问题、对话消息、审核会话、结构化抽取数据、
    审核任务、报告本体，并清理 Redis 缓存和上传文件。
    任一步骤失败则整体回滚。
    """
    try:
        # 1. 收集所有 AuditSession 的 id，用于清理 RobotChatMessage
        session_ids = [str(s.id) for s in db.query(AuditSession.id).all()]

        # 2. 收集所有报告的 file_url，用于清理物理文件
        file_urls = [r.file_url for r in db.query(Report.file_url).all() if r.file_url]

        # 3. 收集所有 AuditTask 的 file_url
        task_file_urls = [t.file_url for t in db.query(AuditTask.file_url).all() if t.file_url]

        # 4. 按依赖顺序逐表删除（子表 → 父表）
        # RobotChatMessage（无 FK，按 session_id 批量删）
        if session_ids:
            db.query(RobotChatMessage).filter(
                RobotChatMessage.session_id.in_(session_ids)
            ).delete(synchronize_session=False)

        # AuditIssue（同时存在 report_id FK 和 task_id FK）
        db.query(AuditIssue).delete(synchronize_session=False)

        # AuditSession
        db.query(AuditSession).delete(synchronize_session=False)

        # 5 张 extracted_* 表
        db.query(ExtractedBasicInfo).delete(synchronize_session=False)
        db.query(ExtractedFinancialIndicator).delete(synchronize_session=False)
        db.query(ExtractedNavPerformance).delete(synchronize_session=False)
        db.query(ExtractedPortfolio).delete(synchronize_session=False)
        db.query(ExtractedShareChange).delete(synchronize_session=False)

        # AuditTask
        db.query(AuditTask).delete(synchronize_session=False)

        # Report（需先解除自引用 parent_version_id，置空后再删）
        db.query(Report).filter(Report.parent_version_id.isnot(None)).update(
            {"parent_version_id": None}, synchronize_session=False
        )
        db.query(Report).delete(synchronize_session=False)

        # 5. 记录审计日志（在 commit 前写入）
        log_action(
            db, user_id=current_user.id, action="clear_all_data",
            target_type="system", target_id="all",
            new_value={"description": "清空报告中心和审核工作台全部数据"},
            ip_address=request.client.host if request else None,
        )

        # 6. 提交事务
        db.commit()

        # 7. 清理 Redis 任务进度缓存（在事务成功后，失败不影响原子性）
        _clear_redis_task_cache()

        # 8. 清理上传文件（best-effort，失败不影响数据一致性）
        _delete_upload_files(file_urls + task_file_urls)

        return {
            "success": True,
            "message": "已清空报告中心和审核工作台全部数据",
            "deleted": {
                "sessions": len(session_ids),
                "file_urls_cleaned": len(file_urls) + len(task_file_urls),
            },
        }

    except Exception as e:
        db.rollback()
        logger.error("清空数据失败: %s", e, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"code": "CLEAR_ALL_FAILED", "message": f"清空数据失败：{e}"},
        )


def _clear_redis_task_cache():
    """清理 Redis 中 audit:task:* 的任务进度缓存"""
    try:
        from ..core.redis_client import get_redis
        r = get_redis()
        keys = r.keys("audit:task:*")
        if keys:
            r.delete(*keys)
            logger.info("已清理 %d 个 Redis 任务缓存", len(keys))
    except Exception as e:
        logger.warning("清理 Redis 缓存失败（不影响数据一致性）: %s", e)


def _delete_upload_files(file_urls: list[str]):
    """删除上传目录中的物理文件（best-effort）"""
    from ..core.file_safety import safe_resolve_upload_path
    deleted = 0
    for url in file_urls:
        try:
            path = safe_resolve_upload_path(url)
            if path.exists():
                path.unlink()
                deleted += 1
        except Exception:
            pass
    if deleted > 0:
        logger.info("已删除 %d 个上传文件", deleted)


@router.get("/reports", response_model=ReportListOut)
async def list_reports(
    status: str | None = None,
    fund_id: str | None = None,
    fund_code: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取报告列表（分页 + 筛选）"""
    query = db.query(Report).options(joinedload(Report.fund))
    if status:
        query = query.filter(Report.status == status)
    if fund_id:
        query = query.filter(Report.fund_id == fund_id)
    if fund_code:
        like = f"%{fund_code}%"
        query = query.join(Fund, Report.fund_id == Fund.id).filter(
            or_(Fund.code.ilike(like), Fund.name.ilike(like))
        )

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
    query = query.order_by(Report.created_at.desc()).limit(10000)
    fname = f"docs_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    return StreamingResponse(
        _reports_csv_stream(query, db),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={fname}"},
    )


@router.get("/reports/current-auditing")
async def get_current_auditing_report(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取当前应进入工作台的报告（优先审核中，其次待复核）"""
    r = (
        db.query(Report)
        .filter(Report.status == "审核中")
        .order_by(Report.created_at.desc())
        .first()
    )
    if not r:
        r = (
            db.query(Report)
            .filter(Report.status == "待复核")
            .order_by(Report.created_at.desc())
            .first()
        )
    return {"report_id": str(r.id) if r else None}


@router.get("/reports/{report_id}", response_model=ReportOut)
async def get_report(
    report_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取报告元数据 + 文档树"""
    try:
        uuid.UUID(report_id)
    except (ValueError, AttributeError):
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})

    r = db.query(Report).options(joinedload(Report.fund)).filter(Report.id == report_id).first()
    if not r:
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})

    issue_counts = _count_issues(r.id, db)
    return _report_to_out(r, issue_counts)


@router.get("/reports/{report_id}/content", response_model=ReportContentOut)
async def get_report_content(
    report_id: str,
    section_id: str | None = None,
    highlight_issues: bool = True,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取报告正文 HTML（含高亮标记）"""
    r = db.query(Report).filter(Report.id == report_id).first()
    if not r:
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})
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
    if not report_type:
        raise HTTPException(
            status_code=422,
            detail={"code": "REPORT_TYPE_REQUIRED", "message": "缺少 report_type（annual/semi/q1-q4）"},
        )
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
    r = db.query(Report).filter(Report.id == report_id).first()
    if not r:
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})

    if r.status == "审核中" and not (body and body.force_rerun):
        raise HTTPException(status_code=409, detail={"code": "AUDIT_IN_PROGRESS", "message": "审核正在进行中"})

    task_id = str(uuid.uuid4())

    r.status = "审核中"
    db.commit()

    session = AuditSession(
        report_id=r.id,
        operator=current_user.id,
    )
    db.add(session)

    log_action(db, user_id=current_user.id, action="trigger_audit", target_type="report",
               target_id=str(r.id), ip_address=request.client.host if request else None)

    db.commit()
    db.refresh(session)

    audit_body = body or AuditRequest()
    if background_tasks:
        background_tasks.add_task(
            run_audit_pipeline, task_id, report_id, str(session.id),
            audit_body.force_rerun, audit_body.rule_scope, audit_body.llm_review,
        )

    return {
        "task_id": task_id,
        "report_id": str(r.id),
        "session_id": str(session.id),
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
    r = db.query(Report).filter(Report.id == report_id).first()
    if not r:
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})

    if not settings.LLM_API_KEY:
        raise HTTPException(status_code=503, detail={"code": "LLM_NOT_CONFIGURED", "message": "LLM API Key 未配置"})

    import asyncio
    from ..services.extraction import extract_structured_data, validate_extraction_data

    raw_text = ""
    sections_dict = []

    # 优先从独立列读取（H-5），回退到 parsed_structure 兼容旧数据
    if r.raw_text:
        raw_text = r.raw_text
    elif r.parsed_structure:
        raw_text = r.parsed_structure.get("raw_text", "")

    if not raw_text and r.file_url:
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
    elif raw_text and r.parsed_structure:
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

    if not raw_text:
        raise HTTPException(status_code=409, detail={"code": "NO_TEXT", "message": "报告无文本内容"})

    task_list = tasks.split(",") if tasks else None
    result = await extract_structured_data(
        sections=sections_dict,
        raw_text=raw_text,
        tasks=task_list,
        report_type=r.report_type,
    )

    extracted_data = result.to_parsed_structure_data()
    if extracted_data:
        if not r.parsed_structure:
            r.parsed_structure = {}
        r.parsed_structure["extracted_data"] = extracted_data

        warnings = validate_extraction_data(extracted_data)
        if warnings:
            r.parsed_structure["extraction_warnings"] = warnings

        db.commit()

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
    r = db.query(Report).filter(Report.id == report_id).first()
    if not r:
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})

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
    r = db.query(Report).filter(Report.id == report_id).first()
    if not r:
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})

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
    r = db.query(Report).options(joinedload(Report.fund)).filter(Report.id == report_id).first()
    if not r:
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})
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
