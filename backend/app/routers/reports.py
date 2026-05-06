"""报告路由"""

import os
import re
import csv
import io
import asyncio
import html as html_lib
import uuid
import logging
from datetime import datetime, timezone
from pathlib import Path
from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Query, UploadFile, File, Request
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import or_, func as sa_func
from sqlalchemy.orm import Session, joinedload
from pydantic import BaseModel as _PydBaseModel

from ..core.config import settings
from ..core.database import get_db
from ..core.security import get_current_user, require_role
from ..models.models import Report, AuditIssue, Fund, AuditSession, Rule, User
from ..schemas.report import AuditRequest, ReportOut, ReportListOut, ReportContentOut, IssueSummary
from ..schemas.issue import IssueOut, IssueListOut
from ..routers.tasks import update_task_progress, complete_task, fail_task, init_task
from ..services.audit_logger import log_action

logger = logging.getLogger(__name__)

router = APIRouter()

# 文件名解析模式：{fund_code}_{report_type}_{rest}.pdf
_FILENAME_PATTERN = re.compile(
    r"^(?P<code>\d{4,8})_(?P<rtype>annual|semi|q[1-4])_(?P<rest>.*?)\.pdf$",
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
    """从上传文件名推断 fund_code/report_type/period_end

    示例: 040008_q1_华安策略优选混合型证券投资基金2025年第1季度报告.pdf
    """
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
            "manager": r.fund.manager,
        }

    summary = IssueSummary(**issue_counts) if issue_counts else IssueSummary()

    # 不暴露物理路径，仅返回逻辑下载地址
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


def _issue_to_out(item: AuditIssue) -> IssueOut:
    """ORM 对象 → 输出 DTO"""
    return IssueOut(
        id=str(item.id),
        report_id=str(item.report_id),
        severity=item.severity,
        section=item.section,
        section_title=item.section_title or item.section,
        title=item.title,
        description=item.description,
        rule_id=str(item.rule_id) if item.rule_id else None,
        highlight_pos=item.highlight_pos,
        diff_value=item.diff_value,
        ai_suggestion=item.ai_suggestion,
        status=item.status,
        handler=str(item.handler) if item.handler else None,
        handled_at=item.handled_at.isoformat() if item.handled_at else None,
        created_at=item.created_at.isoformat() if item.created_at else None,
    )


def _empty_counts() -> dict:
    return {"danger": 0, "warning": 0, "info": 0, "skip": 0}


def _count_issues(report_id, db) -> dict:
    """统计单份报告的问题数量（已忽略状态归入 skip，与 severity 解耦）"""
    rows = (
        db.query(AuditIssue.severity, AuditIssue.status, sa_func.count(AuditIssue.id))
        .filter(AuditIssue.report_id == report_id)
        .group_by(AuditIssue.severity, AuditIssue.status)
        .all()
    )
    counts = _empty_counts()
    for severity, status, cnt in rows:
        if status == "已忽略":
            counts["skip"] += int(cnt)
        elif severity in counts:
            counts[severity] += int(cnt)
    return counts


def _batch_count_issues(report_ids: list, db) -> dict:
    """批量统计多个报告的问题数量，避免 N+1 查询"""
    if not report_ids:
        return {}
    rows = (
        db.query(
            AuditIssue.report_id,
            AuditIssue.severity,
            AuditIssue.status,
            sa_func.count(AuditIssue.id),
        )
        .filter(AuditIssue.report_id.in_(report_ids))
        .group_by(AuditIssue.report_id, AuditIssue.severity, AuditIssue.status)
        .all()
    )
    result: dict = {str(rid): _empty_counts() for rid in report_ids}
    for rid, severity, status, cnt in rows:
        bucket = result.setdefault(str(rid), _empty_counts())
        if status == "已忽略":
            bucket["skip"] += int(cnt)
        elif severity in bucket:
            bucket[severity] += int(cnt)
    return result


# ---- Endpoints ----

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
    """获取报告列表（分页 + 筛选）

    支持按 fund_code / 基金名称模糊匹配（用于全局搜索）。
    """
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

    # 一次聚合查询获取所有报告的问题统计，避免 N+1
    counts_map = _batch_count_issues([r.id for r in items], db)
    result = [_report_to_out(r, counts_map.get(str(r.id))) for r in items]

    return ReportListOut(total=total, page=page, page_size=page_size, items=result)


# ---- 报告导出（必须定义在 /reports/{report_id} 之前，避免静态路径被动态路由损处取代）----

def _reports_csv_stream(reports: list, counts_map: dict):
    """生成报告列表 CSV 流（UTF-8 with BOM，Excel 可直接打开）"""
    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow([
        "报告 ID", "基金代码", "基金名称", "报告类型", "报告期末",
        "版本", "状态", "严重问题", "警告", "提示", "已忽略", "创建时间",
    ])
    for r in reports:
        c = counts_map.get(str(r.id), _empty_counts())
        writer.writerow([
            str(r.id),
            r.fund.code if r.fund else "",
            r.fund.name if r.fund else "",
            r.report_type,
            str(r.period_end),
            r.version,
            r.status,
            c["danger"], c["warning"], c["info"], c["skip"],
            r.created_at.isoformat() if r.created_at else "",
        ])
    yield buf.getvalue().encode("utf-8")


@router.get("/reports/export")
async def export_reports(
    status: str | None = None,
    fund_code: str | None = None,
    format: str = Query("csv", pattern="^(csv|xlsx)$"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """导出报告列表（当前仅支持 CSV）"""
    query = db.query(Report).options(joinedload(Report.fund))
    if status:
        query = query.filter(Report.status == status)
    if fund_code:
        like = f"%{fund_code}%"
        query = query.join(Fund, Report.fund_id == Fund.id).filter(
            or_(Fund.code.ilike(like), Fund.name.ilike(like))
        )
    reports = query.order_by(Report.created_at.desc()).limit(10000).all()
    counts_map = _batch_count_issues([r.id for r in reports], db)
    fname = f"reports_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    return StreamingResponse(
        _reports_csv_stream(reports, counts_map),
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
    query = db.query(Report).options(joinedload(Report.fund))
    if body.ids:
        query = query.filter(Report.id.in_(body.ids))
    reports = query.order_by(Report.created_at.desc()).limit(10000).all()
    counts_map = _batch_count_issues([r.id for r in reports], db)
    fname = f"docs_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
    return StreamingResponse(
        _reports_csv_stream(reports, counts_map),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f"attachment; filename={fname}"},
    )


@router.get("/reports/{report_id}", response_model=ReportOut)
async def get_report(
    report_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取报告元数据 + 文档树

    注：report_id 必须为 UUID 格式，避免屏蔽其他 /reports/xxx 静态路径。
    """
    # 初步过滤 UUID 格式，避免 "/reports/export" 这类路由被误匹配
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

    content_html = r.parsed_structure.get("content_html", "")

    total_sections = len(r.parsed_structure.get("document_tree", []))
    total_chars = r.parsed_structure.get("total_chars", len(content_html))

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
    """上传 PDF 报告并创建记录

    fund_id / fund_code / report_type / period_end 任一缺失时，会尝试从
    文件名（{fund_code}_{report_type}_*.pdf）推断；推断失败则返回 422。
    """
    # 尝试从文件名补全必填字段
    parsed = _parse_upload_filename(file.filename or "")
    if not fund_id and not fund_code:
        fund_code = parsed.get("fund_code")
    if not report_type:
        report_type = parsed.get("report_type")
    if not period_end:
        period_end = parsed.get("period_end")

    # 验证基金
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

    # 验证文件扩展名
    if not file.filename or not file.filename.lower().endswith(".pdf"):
        raise HTTPException(status_code=400, detail={"code": "INVALID_FILE", "message": "仅支持 PDF 文件"})

    # 读取文件内容并检查大小
    content = await file.read()
    max_bytes = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
    if len(content) > max_bytes:
        raise HTTPException(status_code=413, detail={"code": "FILE_TOO_LARGE", "message": f"文件超过 {settings.MAX_UPLOAD_SIZE_MB}MB 限制"})

    # 验证 PDF 魔术字节（防止伪造扩展名）
    if len(content) < 5 or not content.startswith(b"%PDF-"):
        raise HTTPException(
            status_code=400,
            detail={"code": "INVALID_PDF", "message": "文件内容不是有效的 PDF（魔术字节检验失败）"},
        )

    # 保存文件
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    file_id = str(uuid.uuid4())
    file_path = os.path.join(settings.UPLOAD_DIR, f"{file_id}.pdf")
    with open(file_path, "wb") as f:
        f.write(content)

    # 创建报告记录
    report = Report(
        fund_id=fund.id,
        report_type=report_type,
        period_end=period_end,
        version="初稿",
        file_url=file_path,
        status="待审核",
    )
    db.add(report)

    log_action(db, user_id=current_user.id, action="upload_report", target_type="report",
               target_id=str(report.id), new_value={"fund_id": str(fund.id), "report_type": report_type})

    db.commit()
    db.refresh(report)

    return {
        "id": str(report.id),
        "fund_id": str(report.fund_id),
        "fund_code": fund.code,
        "report_type": report.report_type,
        "period_end": str(report.period_end),
        # 只返回逻辑下载 URL，不暴露服务器路径
        "file_url": _make_download_url(report.id),
        "status": report.status,
    }


@router.post("/reports/{report_id}/audit")
async def trigger_audit(
    report_id: str,
    body: AuditRequest | None = None,
    background_tasks: BackgroundTasks = None,
    request: Request = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "reviewer")),
):
    """触发审核任务（异步执行）"""
    r = db.query(Report).filter(Report.id == report_id).first()
    if not r:
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})

    # 如果已有未完成的审核，且非强制重跑
    if r.status == "审核中" and not (body and body.force_rerun):
        raise HTTPException(status_code=409, detail={"code": "AUDIT_IN_PROGRESS", "message": "审核正在进行中"})

    task_id = str(uuid.uuid4())

    # 更新报告状态
    r.status = "审核中"
    db.commit()

    # 创建审核会话
    session = AuditSession(
        report_id=r.id,
        operator=current_user.id,
    )
    db.add(session)

    log_action(db, user_id=current_user.id, action="trigger_audit", target_type="report",
               target_id=str(r.id), ip_address=request.client.host if request else None)

    db.commit()
    db.refresh(session)

    # 后台执行审核管道
    audit_body = body or AuditRequest()
    if background_tasks:
        background_tasks.add_task(
            _run_audit_pipeline, task_id, report_id, str(session.id),
            audit_body.force_rerun, audit_body.rule_scope, audit_body.llm_review,
        )

    return {
        "task_id": task_id,
        "report_id": str(r.id),
        "session_id": str(session.id),
        "status": "pending",
        "created_at": datetime.now(timezone.utc).isoformat(),
    }


async def _run_audit_pipeline(
    task_id: str,
    report_id: str,
    session_id: str,
    force_rerun: bool = False,
    rule_scope: list[str] | None = None,
    llm_review: bool = True,
):
    """后台审核 Pipeline: PDF解析 → 文本预处理 → LLM结构化提取 → 规则引擎 → LLM复核 → 结果入库"""
    from ..core.database import SessionLocal
    from ..services.parser import parse_pdf, parse_pdf_bytes
    from ..services.preprocessor import preprocess
    from ..services.extraction import extract_structured_data, validate_extraction_data
    from ..services.rules_engine import run_rules, RuleContext
    from ..services.robot_service import call_llm_for_review

    logger.info(f"[Pipeline] 开始审核 pipeline: report_id={report_id}, task_id={task_id}")

    # 立即初始化任务条目，避免后续 fail_task 在 _task_store 未创建时静默失效
    init_task(task_id)

    db = SessionLocal()
    try:
        report = db.query(Report).filter(Report.id == report_id).first()
        if not report:
            fail_task(task_id, "报告不存在")
            return

        # ---- Stage 1: PDF 解析 ----
        update_task_progress(task_id, "pdf_parse", 0.1)
        logger.info(f"[Pipeline] Stage 1: PDF解析开始")

        raw_text = ""

        # 1. 优先从已有 parsed_structure 获取 raw_text
        if report.parsed_structure:
            raw_text = report.parsed_structure.get("raw_text", "")

        # 2. 如果没有 raw_text，尝试从 PDF 文件解析（卸载到线程池，避免阻塞事件循环）
        if not raw_text and report.file_url:
            try:
                if os.path.exists(report.file_url):
                    parse_result = await asyncio.to_thread(parse_pdf, report.file_url)
                    raw_text = parse_result["raw_text"]
                else:
                    fail_task(task_id, f"PDF 文件不存在: {report.file_url}")
                    return
            except Exception as e:
                fail_task(task_id, f"PDF 解析失败: {str(e)}")
                return

        update_task_progress(task_id, "pdf_parse", 1.0, 0)
        logger.info(f"[Pipeline] Stage 1 完成: raw_text={len(raw_text)} chars")

        if not raw_text:
            fail_task(task_id, "无法获取文本内容")
            return

        # ---- Stage 2: 文本预处理（CPU 密集，同样卸载到线程池）----
        update_task_progress(task_id, "preprocess", 0.3)
        logger.info(f"[Pipeline] Stage 2: 文本预处理开始")

        structured = await asyncio.to_thread(preprocess, raw_text, report_id=report_id)
        update_task_progress(task_id, "preprocess", 1.0, 0)
        logger.info(f"[Pipeline] Stage 2 完成: {len(structured.sections)} sections")

        # 构建文档树 + HTML 正文
        document_tree = []
        content_parts = []
        for sec in structured.sections:
            node = {
                "id": sec.id,
                "title": sec.title,
                "level": sec.level,
                "children": [],
            }
            if sec.parent_id:
                # 查找父节点挂载；for/else 语义易误用，改用显式标志位
                attached = False
                for parent in document_tree:
                    if _attach_child(parent, sec.parent_id, node):
                        attached = True
                        break
                if not attached:
                    # 未找到父节点，降级挂到根，避免丢失
                    document_tree.append(node)
            else:
                document_tree.append(node)

            # HTML 段落：对来自 PDF 的标题/正文做 HTML 转义，防止 XSS
            safe_title = html_lib.escape(sec.title or "")
            content_parts.append(
                f'<div data-node-id="{html_lib.escape(str(sec.id))}">'
                f'<h{sec.level + 1}>{safe_title}</h{sec.level + 1}>'
            )
            for para in sec.paragraphs:
                content_parts.append(f"<p>{html_lib.escape(para.text or '')}</p>")
            content_parts.append("</div>")

        content_html = "\n".join(content_parts)

        # 更新 parsed_structure
        report.parsed_structure = {
            "document_tree": [n for n in document_tree],
            "content_html": content_html,
            "raw_text": raw_text,
            "total_chars": structured.metadata.get("total_chars", 0),
            "total_sections": len(structured.sections),
        }
        db.commit()

        # ---- Stage 2.5: LLM 结构化数据提取 ----
        update_task_progress(task_id, "llm_extraction", 0.4)

        if settings.LLM_API_KEY:
            try:
                sections_dict = [s.model_dump() for s in structured.sections]
                extraction_result = await extract_structured_data(
                    sections=sections_dict,
                    raw_text=raw_text,
                    report_type=report.report_type,
                )

                # 将提取结果写入 parsed_structure
                extracted_data = extraction_result.to_parsed_structure_data()
                if extracted_data:
                    report.parsed_structure["extracted_data"] = extracted_data

                    # 数据完整性校验
                    warnings = validate_extraction_data(extracted_data)
                    if warnings:
                        report.parsed_structure["extraction_warnings"] = warnings
                        logger.warning(f"提取数据校验警告: {warnings}")

                    db.commit()
                    logger.info(f"LLM 结构化提取完成: {extraction_result.success_count}/5 成功, "
                                f"tokens={extraction_result.total_tokens}")
                else:
                    logger.warning("LLM 结构化提取: 无有效数据")

            except Exception as e:
                logger.error(f"LLM 结构化提取异常（不阻塞后续流程）: {e}", exc_info=True)
        else:
            logger.info("LLM_API_KEY 未配置，跳过结构化数据提取")

        update_task_progress(task_id, "llm_extraction", 1.0)

        # ---- Stage 3: 规则引擎 ----
        update_task_progress(task_id, "rules_engine", 0.5)

        # 清除旧问题（如果是重跑）
        if force_rerun:
            db.query(AuditIssue).filter(AuditIssue.report_id == report_id).delete()

        # 获取提取的结构化数据（如果有）
        extracted_data = None
        if report.parsed_structure:
            extracted_data = report.parsed_structure.get("extracted_data")

        ctx = RuleContext(
            report_id=report_id,
            report_type=report.report_type,
            sections=[s.model_dump() for s in structured.sections],
            extracted_data=extracted_data,
        )
        issue_candidates = run_rules(ctx)
        update_task_progress(task_id, "rules_engine", 1.0, len(issue_candidates))
        logger.info(f"[Pipeline] Stage 3 完成: {len(issue_candidates)} issues")

        # ---- Stage 4: 问题入库 + LLM 复核 ----
        update_task_progress(task_id, "llm_review", 0.8)

        rule_map = {r.code: r for r in db.query(Rule).all()}
        saved_count = 0

        for candidate in issue_candidates:
            # 查找对应规则
            rule_obj = rule_map.get(candidate.rule_code)
            rule_id = rule_obj.id if rule_obj else None

            # 查找对应章节标题（截断防溢出）
            section_title = ""
            for sec in structured.sections:
                if sec.id == candidate.section_id:
                    section_title = (sec.title or "")[:500]
                    break

            # LLM 复核（可选）
            ai_suggestion = None
            if llm_review and rule_obj and settings.LLM_API_KEY:
                try:
                    section_text = ""
                    for sec in structured.sections:
                        if sec.id == candidate.section_id:
                            section_text = sec.full_text
                            break
                    review = await call_llm_for_review(
                        issue_title=candidate.title,
                        issue_description=candidate.description,
                        section_text=section_text,
                        rule_description=rule_obj.description or "",
                    )
                    confirmed = review.get("confirmed")
                    if confirmed is False:
                        continue  # LLM 明确否决，跳过
                    if confirmed is None:
                        # LLM 调用/解析失败：保留 issue 但标记为未复核
                        ai_suggestion = "[未复核] " + (review.get("reasoning") or "")
                    else:
                        ai_suggestion = review.get("reasoning", "")
                except Exception:
                    pass  # LLM 失败不阻塞

            issue = AuditIssue(
                report_id=uuid.UUID(report_id),
                severity=candidate.severity,
                section=candidate.section_id,
                section_title=section_title,
                title=candidate.title,
                description=candidate.description,
                rule_id=rule_id,
                highlight_pos={"type": "text", "nodeId": candidate.node_id} if candidate.node_id else None,
                diff_value="",
                ai_suggestion=ai_suggestion,
                status="待处理",
            )
            db.add(issue)
            saved_count += 1

        # ---- Stage 5: 完成 ----
        report.status = "审核完成"
        logger.info(f"[Pipeline] Stage 5 完成: status=审核完成, saved_count={saved_count}")

        # 更新审核会话
        session = db.query(AuditSession).filter(AuditSession.id == session_id).first()
        if session:
            session.completed_at = datetime.now(timezone.utc)
            session.robot_verdict = f"审核完成，发现 {saved_count} 个问题"
            session.confidence = 0.80

        db.commit()
        complete_task(task_id, saved_count)

    except Exception as e:
        logger.error(f"[Pipeline] 审核管道异常: {e}", exc_info=True)
        fail_task(task_id, str(e))
        # 回滚报告状态
        try:
            report = db.query(Report).filter(Report.id == report_id).first()
            if report and report.status == "审核中":
                report.status = "待审核"
                db.commit()
        except Exception:
            pass
    finally:
        db.close()


def _attach_child(parent: dict, target_id: str, child: dict) -> bool:
    """递归将子节点挂载到文档树"""
    if parent["id"] == target_id:
        parent["children"].append(child)
        return True
    for sub in parent.get("children", []):
        if _attach_child(sub, target_id, child):
            return True
    return False


@router.post("/reports/{report_id}/extract")
async def extract_report_data(
    report_id: str,
    tasks: str | None = None,  # 逗号分隔的任务名, 如 "task1_classify,task2_financial"
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """
    单独触发/重新提取报告的结构化数据

    如果 parsed_structure 中已有 raw_text，直接使用；
    否则尝试从 PDF 文件重新解析。
    """
    r = db.query(Report).filter(Report.id == report_id).first()
    if not r:
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})

    if not settings.LLM_API_KEY:
        raise HTTPException(status_code=503, detail={"code": "LLM_NOT_CONFIGURED", "message": "LLM API Key 未配置"})

    # 获取文本
    raw_text = ""
    sections_dict = []

    if r.parsed_structure:
        raw_text = r.parsed_structure.get("raw_text", "")

    if not raw_text and r.file_url and os.path.exists(r.file_url):
        from ..services.parser import parse_pdf
        from ..services.preprocessor import preprocess

        parse_result = parse_pdf(r.file_url)
        raw_text = parse_result["raw_text"]
        structured = preprocess(raw_text, report_id=report_id)
        sections_dict = [s.model_dump() for s in structured.sections]
    elif raw_text and r.parsed_structure:
        # 从已有的 parsed_structure 重建 sections
        from ..services.preprocessor import preprocess
        structured = preprocess(raw_text, report_id=report_id)
        sections_dict = [s.model_dump() for s in structured.sections]

    if not raw_text:
        raise HTTPException(status_code=409, detail={"code": "NO_TEXT", "message": "报告无文本内容"})

    # 执行提取
    task_list = tasks.split(",") if tasks else None
    result = await extract_structured_data(
        sections=sections_dict,
        raw_text=raw_text,
        tasks=task_list,
        report_type=r.report_type,
    )

    # 写入 parsed_structure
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


# ==================== 补齐的端点（与前端契约对齐）====================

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
    """提交报告复核：创建一个复核会话记录并更新状态"""
    r = db.query(Report).filter(Report.id == report_id).first()
    if not r:
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})

    old_status = r.status
    r.status = "待复核"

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
    """下载报告原始 PDF 文件"""
    r = db.query(Report).options(joinedload(Report.fund)).filter(Report.id == report_id).first()
    if not r:
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})
    if not r.file_url:
        raise HTTPException(status_code=404, detail={"code": "FILE_NOT_FOUND", "message": "报告未关联文件"})

    # 路径合法性校验：必须在 UPLOAD_DIR 下，防止路径穿越
    upload_root = Path(settings.UPLOAD_DIR).resolve()
    file_path = Path(r.file_url).resolve()
    try:
        file_path.relative_to(upload_root)
    except ValueError:
        logger.warning(f"拒绝外部路径下载: report={report_id} path={r.file_url}")
        raise HTTPException(status_code=403, detail={"code": "FORBIDDEN_PATH", "message": "拒绝访问该路径"})
    if not file_path.exists():
        raise HTTPException(status_code=404, detail={"code": "FILE_NOT_FOUND", "message": "文件已丢失"})

    fund_name = (r.fund.name if r.fund else "report") or "report"
    safe_fund = re.sub(r"[\\/:*?\"<>|]", "_", fund_name)
    download_name = f"{safe_fund}_{r.report_type}_{r.period_end}.pdf"

    return FileResponse(
        path=str(file_path),
        media_type="application/pdf",
        filename=download_name,
    )


def _reports_csv_stream_legacy_REMOVED(reports: list, counts_map: dict):
    """[已废弃] 该实现已上提至 list_reports 后面，避免路由冲突。"""
    if False:  # 保留函数体占位，不导出
        yield b""
