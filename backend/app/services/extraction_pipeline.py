"""#3 信息提取流水线 — 解析、结构化提取、SQL 落库，完成后链式触发审文审核。"""

from __future__ import annotations

import asyncio
import html as html_lib
import logging
import uuid
from pathlib import Path
from types import SimpleNamespace

from ..core.config import settings
from ..models.models import AuditSession, Report, User
from ..routers.tasks import fail_task, init_task, update_task_progress
from .audit_pipeline import _build_document_tree, run_audit_pipeline
from .scanner import update_scan_log_stage

logger = logging.getLogger(__name__)

_MAX_CONCURRENT_EXTRACTIONS = 3
_extraction_semaphore = asyncio.Semaphore(_MAX_CONCURRENT_EXTRACTIONS)


def _markdown_table_to_html(markdown_text: str) -> str:
    """将 Markdown 格式的表格转换为 HTML <table> 元素"""
    import html as html_lib
    import re
    lines = markdown_text.strip().split("\n")
    if not lines:
        return ""
        
    html_parts = ["<table class='doc-table'>"]
    in_thead = False
    in_tbody = False
    
    for line in lines:
        line_strip = line.strip()
        if not line_strip.startswith("|") or not line_strip.endswith("|"):
            continue
            
        cols = [c.strip() for c in line_strip.split("|")[1:-1]]
        
        # 检查是否为分隔行 (如 | --- | --- |)
        if all(re.match(r"^:?-+:?$", c) for c in cols):
            if in_thead:
                html_parts.append("</thead>")
                in_thead = False
            continue
            
        if not in_thead and not in_tbody and len(html_parts) == 1:
            html_parts.append("<thead>")
            in_thead = True
            row_html = "<tr>" + "".join(f"<th>{html_lib.escape(c)}</th>" for c in cols) + "</tr>"
            html_parts.append(row_html)
        else:
            if not in_tbody:
                if in_thead:
                    html_parts.append("</thead>")
                    in_thead = False
                html_parts.append("<tbody>")
                in_tbody = True
            row_html = "<tr>" + "".join(f"<td>{html_lib.escape(c)}</td>" for c in cols) + "</tr>"
            html_parts.append(row_html)
            
    if in_thead:
        html_parts.append("</thead>")
    if in_tbody:
        html_parts.append("</tbody>")
        
    html_parts.append("</table>")
    return "\n".join(html_parts)


def _structured_from_sections(sections_data: list[dict]) -> SimpleNamespace:
    return SimpleNamespace(
        sections=[
            SimpleNamespace(
                id=s.get("id"),
                title=s.get("title"),
                full_text=s.get("full_text", ""),
                paragraphs=[SimpleNamespace(text=p.get("text", "")) for p in s.get("paragraphs", [])],
            )
            for s in sections_data
        ]
    )


async def run_audit_with_limit(task_id: str, report_id: str, session_id: str) -> None:
    """审核入口：与手动 POST /audit 共用 pipeline 内部的两把锁。"""
    await run_audit_pipeline(
        task_id=task_id,
        report_id=report_id,
        session_id=session_id,
        audit_only=True,
    )


async def run_extraction_pipeline(task_id: str, report_id: str) -> None:
    async with _extraction_semaphore:
        session_id = await _run_extraction_pipeline_body(task_id, report_id)
    if session_id:
        await run_audit_with_limit(task_id, report_id, session_id)


async def resume_interrupted_pipelines() -> dict[str, int]:
    """重投被进程重启打断的报告，返回各阶段重投数量。

    提取/审核任务由 asyncio.create_task 排队，进程重启后全部丢失：
    - "待提取"/"待审核"：重新跑完整提取 pipeline（会重建审核会话）
    - "审核中"：提取已完成，用最近一次 AuditSession 只补跑审核
    """
    from ..core.database import SessionLocal

    db = SessionLocal()
    try:
        rows = (
            db.query(Report.id, Report.status)
            .filter(Report.status.in_(["待提取", "待审核", "审核中"]))
            .all()
        )
        pending_extract = [str(r[0]) for r in rows if r[1] in ("待提取", "待审核")]
        pending_audit = [str(r[0]) for r in rows if r[1] == "审核中"]

        session_by_report: dict[str, str] = {}
        if pending_audit:
            for report_id, session_id in (
                db.query(AuditSession.report_id, AuditSession.id)
                .filter(AuditSession.report_id.in_([uuid.UUID(r) for r in pending_audit]))
                .order_by(AuditSession.started_at.desc())
                .all()
            ):
                session_by_report.setdefault(str(report_id), str(session_id))
    finally:
        db.close()

    for report_id in pending_extract:
        task_id = str(uuid.uuid4())
        init_task(task_id)
        asyncio.create_task(
            run_extraction_pipeline(task_id=task_id, report_id=report_id)
        )

    for report_id in pending_audit:
        task_id = str(uuid.uuid4())
        init_task(task_id)
        session_id = session_by_report.get(report_id)
        if session_id:
            asyncio.create_task(
                run_audit_with_limit(task_id, report_id, session_id)
            )
        else:
            asyncio.create_task(
                run_extraction_pipeline(task_id=task_id, report_id=report_id)
            )

    return {"extract": len(pending_extract), "audit": len(pending_audit)}


async def _run_extraction_pipeline_body(task_id: str, report_id: str) -> str | None:
    from ..core.database import SessionLocal
    from ..services.parser import parse_pdf
    from ..services.preprocessor import preprocess
    from ..services.docx_parser import detect_file_type
    from ..services.docx_preprocessor import preprocess_docx
    from ..services.extraction import extract_structured_data, validate_extraction_data
    from ..services.extraction_dispatcher import ExtractionDispatcher
    from ..services.extraction_persistence import persist_extracted_data
    from ..services.report_template import ReportTemplateRegistry, PreprocessingContext
    from ..core.llm_client import get_audit_client

    db = None
    try:
        # Redis 故障不得让报告卡在「待提取/审核中」：init_task 与
        # update_scan_log_stage 移入 try，SessionLocal 延迟到其后创建。
        init_task(task_id, report_id=str(report_id))
        update_scan_log_stage(task_id, status="extracting", sub_stage="init")
        db = SessionLocal()
        report = db.query(Report).filter(Report.id == report_id).first()
        if not report:
            fail_task(task_id, "报告不存在")
            return None

        update_task_progress(task_id, "info_extract", 0.05)
        update_scan_log_stage(task_id, sub_stage="doc_parse")

        if not report.file_url:
            fail_task(task_id, "报告未关联文件")
            return None

        from ..core.file_safety import safe_resolve_upload_path

        try:
            file_path_obj = safe_resolve_upload_path(report.file_url)
        except Exception:
            file_path_obj = None
        if not file_path_obj or not file_path_obj.exists():
            fail_task(task_id, "文件不存在")
            return None

        file_path_str = str(file_path_obj)
        file_type = detect_file_type(file_path_str)
        fund_type = report.fund.type if report.fund else ""
        template = ReportTemplateRegistry.match(report.report_type, fund_type)
        preprocessing_ctx = PreprocessingContext.from_template(
            template=template,
            report_type=report.report_type,
            fund_type=fund_type,
        )

        if file_type == "docx":
            structured = await asyncio.to_thread(preprocess_docx, file_path_str, report_id)
            raw_text = "\n".join(sec.full_text + "\n" for sec in structured.sections)
        else:
            parse_result = await asyncio.to_thread(parse_pdf, file_path_str)
            raw_text = parse_result["raw_text"]
            structured = await asyncio.to_thread(preprocess, raw_text, report_id=report_id)

        update_task_progress(task_id, "info_extract", 0.35)
        # 零 LLM 模式（FR-M7）：LLM 提取阶段整体不执行，不得发其 scan-log 子阶段
        # （避免「未执行却上报完成」的虚假信号）。
        zero_llm_mode = getattr(settings, "SERVER_ZERO_LLM_MODE", False) is True
        if not zero_llm_mode:
            update_scan_log_stage(task_id, sub_stage="llm_extraction")

        document_tree = _build_document_tree(structured.sections)

        # DOCX 使用原生高保真 HTML 转换，保留格式、表格、图片；PDF 保持原有文本流水线
        if file_type == "docx":
            from .docx_html_converter import convert_docx_to_html
            content_html = await asyncio.to_thread(
                convert_docx_to_html, file_path_str, structured.sections
            )
        else:
            content_parts = []
            for sec in structured.sections:
                safe_title = html_lib.escape(sec.title or "")
                content_parts.append(
                    f'<div data-node-id="{html_lib.escape(str(sec.id))}">'
                    f'<h{sec.level + 1}>{safe_title}</h{sec.level + 1}>'
                )
                # 支持表格结构：按块切分，支持 markdown 表格解析成 HTML 表格
                blocks = (sec.full_text or "").split("\n\n")
                for block in blocks:
                    block_strip = block.strip()
                    if not block_strip:
                        continue
                    lines = block_strip.split("\n")
                    if len(lines) >= 2 and all(l.strip().startswith("|") and l.strip().endswith("|") for l in lines):
                        table_html = _markdown_table_to_html(block_strip)
                        content_parts.append(table_html)
                    else:
                        for line in block_strip.split("\n"):
                            line_clean = line.strip()
                            if line_clean:
                                content_parts.append(f"<p>{html_lib.escape(line_clean)}</p>")
                content_parts.append("</div>")
            content_html = "\n".join(content_parts)

        sections_dict = [s.model_dump() for s in structured.sections]
        report.raw_text = raw_text
        report.content_html = content_html
        new_parsed_structure = {
            "document_tree": document_tree,
            "sections": sections_dict,
            "total_chars": structured.metadata.get("total_chars", 0),
            "total_sections": len(structured.sections),
            "source_format": file_type,
            "template_id": preprocessing_ctx.template.template_id,
            "template_display_name": preprocessing_ctx.template.display_name,
            "section_framework": preprocessing_ctx.section_framework,
        }
        # 零 LLM 全量重解析无法重建历史 LLM 产物，沿用原值供跨期与后续标准模式消费。
        if settings.SERVER_ZERO_LLM_MODE and isinstance(report.parsed_structure, dict):
            for _artifact_key in ("extracted_data", "extraction_output", "extraction_warnings"):
                if _artifact_key in report.parsed_structure:
                    new_parsed_structure[_artifact_key] = report.parsed_structure[_artifact_key]
        report.parsed_structure = new_parsed_structure
        db.commit()

        extracted_data: dict = {}
        # Stage 2.5 LLM 结构化提取门禁：零 LLM 模式或未配置 Key 均不执行
        llm_extraction_enabled = bool(
            settings.LLM_API_KEY and not settings.SERVER_ZERO_LLM_MODE
        )
        if llm_extraction_enabled:
            try:
                extraction_result = await extract_structured_data(
                    sections=sections_dict,
                    raw_text=raw_text,
                    report_type=report.report_type,
                )
                extracted_data = extraction_result.to_parsed_structure_data() or {}
                if extracted_data:
                    report.parsed_structure["extracted_data"] = extracted_data
                    warnings = validate_extraction_data(extracted_data)
                    if warnings:
                        report.parsed_structure["extraction_warnings"] = warnings
                    db.commit()
            except Exception as e:
                logger.error("[Extraction] LLM 提取异常: %s", e, exc_info=True)

        # Stage 3 内容提取调度：零 LLM 模式彻底跳过（不构造 LLM 客户端、不调度）
        if not settings.SERVER_ZERO_LLM_MODE:
            llm_for_extraction = get_audit_client() if llm_extraction_enabled else None
            try:
                extraction_output = await ExtractionDispatcher.dispatch(
                    sections=sections_dict,
                    preprocessing_ctx=preprocessing_ctx,
                    llm_client=llm_for_extraction,
                )
                if extraction_output:
                    report.parsed_structure["extraction_output"] = extraction_output.to_dict()
                    db.commit()
            except Exception as e:
                logger.error("[Extraction] 内容提取调度异常: %s", e, exc_info=True)

        # 零 LLM 模式无法重建 LLM 提取产物：无新提取结果时不得重写 extracted_* 表
        # （persist_extracted_data 会先删后插），否则重跑/中断会静默清空历史 LLM 提取数据。
        if settings.SERVER_ZERO_LLM_MODE and not extracted_data:
            logger.info(
                "[Extraction] 零 LLM 模式且无新提取结果，保留既有 extracted_* 数据"
                "（跳过 persist_extracted_data）report_id=%s",
                report_id,
            )
        else:
            persist_extracted_data(
                db,
                report_id,
                extracted_data,
                file_path=file_path_str,
                file_name=Path(file_path_str).name,
                fund_type=fund_type,
            )

        report.status = "待审核"
        db.commit()
        update_task_progress(task_id, "info_extract", 1.0)
        update_scan_log_stage(task_id, status="classifying", sub_stage="extraction_done")

        system_user = db.query(User).filter(User.role == "admin").first()
        operator_id = system_user.id if system_user else uuid.uuid4()
        report.status = "审核中"
        session = AuditSession(report_id=report.id, operator=operator_id)
        db.add(session)
        db.commit()
        db.refresh(session)
        return str(session.id)
    except Exception as e:
        logger.error("[Extraction] 信息提取失败: %s", e, exc_info=True)
        if db is not None:
            db.rollback()
        try:
            fail_task(task_id, str(e))
        except Exception:  # noqa: BLE001 — Redis 故障仅告警
            logger.warning(
                "[Extraction] 失败状态写入 Redis 失败 task_id=%s", task_id, exc_info=True,
            )
        recovery_db = SessionLocal()
        try:
            r = recovery_db.query(Report).filter(Report.id == report_id).first()
            if r and r.status in ("待提取", "审核中"):
                r.status = "待提取"
                recovery_db.commit()
        except Exception:
            pass
        finally:
            recovery_db.close()
        return None
    finally:
        if db is not None:
            db.close()
