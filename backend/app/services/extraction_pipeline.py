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


def _safe_init_task(task_id: str, **kwargs) -> None:
    try:
        init_task(task_id, **kwargs)
    except Exception:  # noqa: BLE001 — Redis 故障不得阻塞提取/恢复主流程
        logger.warning(
            "[Extraction] Redis init_task 写入失败（已忽略）task_id=%s",
            task_id, exc_info=True,
        )


def _safe_update_task_progress(task_id: str, *args, **kwargs) -> None:
    try:
        update_task_progress(task_id, *args, **kwargs)
    except Exception:  # noqa: BLE001 — Redis 故障不得阻塞提取主流程
        logger.warning(
            "[Extraction] Redis 进度更新失败（已忽略）task_id=%s",
            task_id, exc_info=True,
        )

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


async def run_audit_with_limit(
    task_id: str,
    report_id: str,
    session_id: str,
    *,
    raise_on_error: bool = False,
    persist_failure: bool = True,
) -> None:
    """审核入口：与手动 POST /audit 共用 pipeline 内部的两把锁。"""
    kwargs: dict[str, Any] = {"audit_only": True}
    if raise_on_error:
        kwargs["raise_on_error"] = True
    if not persist_failure:
        kwargs["persist_failure"] = False
    await run_audit_pipeline(
        task_id=task_id,
        report_id=report_id,
        session_id=session_id,
        **kwargs,
    )


async def run_extraction_pipeline(
    task_id: str,
    report_id: str,
    *,
    session_id: str | None = None,
    operator_id: str | None = None,
    raise_on_error: bool = False,
    persist_failure: bool = True,
) -> None:
    async with _extraction_semaphore:
        # 兼容既有 2 参 fake_body monkeypatch：仅在携带额外关键字时才传。
        body_kwargs: dict[str, Any] = {}
        if session_id is not None:
            body_kwargs["session_id"] = session_id
        if operator_id is not None:
            body_kwargs["operator_id"] = operator_id
        if raise_on_error:
            body_kwargs["raise_on_error"] = True
        if not persist_failure:
            body_kwargs["persist_failure"] = False
        if body_kwargs:
            resolved_session_id = await _run_extraction_pipeline_body(
                task_id, report_id, **body_kwargs,
            )
        else:
            resolved_session_id = await _run_extraction_pipeline_body(task_id, report_id)
    if resolved_session_id:
        await run_audit_with_limit(
            task_id,
            report_id,
            resolved_session_id,
            raise_on_error=raise_on_error,
            persist_failure=persist_failure,
        )


def _idempotency_owns_active_session(record, latest_session) -> bool:
    """幂等行只在“最新审计会话 == 其 task_id”时拥有该报告的恢复权。

    判定本体单一归属于 `integration_idempotency`（N-8），此处保留兼容入口。
    """
    from . import integration_idempotency

    return integration_idempotency.idempotency_owns_active_session(record, latest_session)


def _resolve_extraction_session(
    db, report, *, session_id: str | None, operator_id: str | None,
) -> AuditSession:
    """提取末尾的单一会话解析：幂等路径复用既有 AuditSession，旧路径保持缺省建会话。"""
    if session_id is None:
        system_user = db.query(User).filter(User.role == "admin").first()
        resolved_operator = (
            uuid.UUID(operator_id) if operator_id
            else system_user.id if system_user else uuid.uuid4()
        )
        session = AuditSession(report_id=report.id, operator=resolved_operator)
        db.add(session)
    else:
        session = db.get(AuditSession, uuid.UUID(session_id))
        if session is None or session.report_id != report.id:
            raise ValueError("EXTRACTION_SESSION_MISMATCH")
    db.commit()  # 同时持久化前面的 report.status="审核中"
    db.refresh(session)
    return session


async def resume_interrupted_pipelines() -> dict[str, int]:
    """重投被进程重启打断的报告，返回各阶段重投数量。

    一次短批量查询（三态报告 + 每报告最新 AuditSession + 幂等行）后立即
    db.close()；幂等归属报告只走 `schedule_idempotent_pipeline`（pending 才
    入队，done 跳过），绝不落入旧随机 task_id 分支；每条报告让出事件循环，
    不在 lifespan 循环内连续借锁连接。旧分支同样经统一强引用调度器 + 报告级
    租约（try）入队，租约被占的报告直接跳过，绝不并发写同一报告。
    """
    from ..core.database import SessionLocal
    from ..models.models import IntegrationUploadIdempotency
    from . import integration_idempotency

    db = SessionLocal()
    try:
        rows = (
            db.query(Report.id, Report.status)
            .filter(Report.status.in_(["待提取", "待审核", "审核中"]))
            .all()
        )
        report_ids = [r[0] for r in rows]

        latest_session_by_report: dict[uuid.UUID, SimpleNamespace] = {}
        idempotency_by_report: dict[uuid.UUID, IntegrationUploadIdempotency] = {}
        if report_ids:
            # 三态报告全部取最新会话（修正旧码只查 pending_audit 的范围）；
            # 活跃会话优先 + 确定性 tie-breaker（started_at 是事务时间戳）。
            for row in (
                db.query(
                    AuditSession.report_id,
                    AuditSession.id,
                    AuditSession.pipeline_failed_at,
                    AuditSession.pipeline_error,
                )
                .filter(AuditSession.report_id.in_(report_ids))
                .order_by(*integration_idempotency.latest_session_ordering())
                .all()
            ):
                report_id = row[0]
                session_id = row[1]
                pipeline_failed_at = row[2] if len(row) > 2 else None
                pipeline_error = row[3] if len(row) > 3 else None
                latest_session_by_report.setdefault(
                    report_id,
                    SimpleNamespace(
                        id=session_id,
                        pipeline_failed_at=pipeline_failed_at,
                        pipeline_error=pipeline_error,
                    ),
                )
            for record in (
                db.query(IntegrationUploadIdempotency)
                .filter(IntegrationUploadIdempotency.report_id.in_(report_ids))
                .all()
            ):
                idempotency_by_report[record.report_id] = record
        bind = db.get_bind()
    finally:
        db.close()

    extract_count = 0
    audit_count = 0
    for report_id, status in rows:
        rid = str(report_id)
        record = idempotency_by_report.get(report_id)
        latest_session = latest_session_by_report.get(report_id)
        if (
            latest_session is not None
            and (latest_session.pipeline_failed_at is not None or latest_session.pipeline_error)
        ):
            logger.info(
                "[Resume] 跳过已持久失败会话 report_id=%s session_id=%s",
                rid,
                latest_session.id,
            )
            continue

        if record is not None and _idempotency_owns_active_session(record, latest_session):
            # 幂等拥有的报告（pending/done、scheduled/busy）都不进旧随机 task_id 分支。
            if record.dispatch_state == "pending":
                if status in ("待提取", "待审核"):
                    extract_count += 1
                else:
                    audit_count += 1
                integration_idempotency.schedule_idempotent_pipeline(rid)
        elif status in ("待提取", "待审核"):
            extract_count += 1
            task_id = str(uuid.uuid4())
            _safe_init_task(task_id, report_id=rid)
            integration_idempotency.spawn_report_pipeline(
                rid, run_extraction_pipeline, bind=bind,
                kwargs={"task_id": task_id, "report_id": rid},
                task_id=task_id,
            )
        else:
            audit_count += 1
            if latest_session is not None:
                task_id = str(latest_session.id)
                _safe_init_task(task_id, report_id=rid)
                integration_idempotency.spawn_report_pipeline(
                    rid, run_audit_with_limit, bind=bind,
                    args=(task_id, rid, str(latest_session.id)),
                    task_id=task_id,
                )
            else:
                task_id = str(uuid.uuid4())
                _safe_init_task(task_id, report_id=rid)
                integration_idempotency.spawn_report_pipeline(
                    rid, run_extraction_pipeline, bind=bind,
                    kwargs={"task_id": task_id, "report_id": rid},
                    task_id=task_id,
                )
        await asyncio.sleep(0)

    return {"extract": extract_count, "audit": audit_count}


async def _run_extraction_pipeline_body(
    task_id: str,
    report_id: str,
    *,
    session_id: str | None = None,
    operator_id: str | None = None,
    raise_on_error: bool = False,
    persist_failure: bool = True,
) -> str | None:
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
        _safe_init_task(task_id, report_id=str(report_id))
        update_scan_log_stage(task_id, status="extracting", sub_stage="init")
        db = SessionLocal()
        report = db.query(Report).filter(Report.id == report_id).first()
        if not report:
            raise RuntimeError("报告不存在")

        _safe_update_task_progress(task_id, "info_extract", 0.05)
        update_scan_log_stage(task_id, sub_stage="doc_parse")

        if not report.file_url:
            raise RuntimeError("报告未关联文件")

        from ..core.file_safety import safe_resolve_upload_path

        try:
            file_path_obj = safe_resolve_upload_path(report.file_url)
        except Exception:
            file_path_obj = None
        if not file_path_obj or not file_path_obj.exists():
            raise FileNotFoundError("文件不存在")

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

        _safe_update_task_progress(task_id, "info_extract", 0.35)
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
                    from sqlalchemy.orm.attributes import flag_modified

                    report.parsed_structure["extracted_data"] = extracted_data
                    warnings = validate_extraction_data(extracted_data)
                    if warnings:
                        report.parsed_structure["extraction_warnings"] = warnings
                    flag_modified(report, "parsed_structure")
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
                    from sqlalchemy.orm.attributes import flag_modified

                    report.parsed_structure["extraction_output"] = extraction_output.to_dict()
                    flag_modified(report, "parsed_structure")
                    db.commit()
            except Exception as e:
                logger.error("[Extraction] 内容提取调度异常: %s", e, exc_info=True)

        # 零 LLM 模式无法重建 LLM 提取产物：不得重写 extracted_* 表
        # （persist_extracted_data 会先删后插），否则重跑/中断会静默清空历史 LLM 提取数据。
        if settings.SERVER_ZERO_LLM_MODE:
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
        _safe_update_task_progress(task_id, "info_extract", 1.0)
        update_scan_log_stage(task_id, status="classifying", sub_stage="extraction_done")

        report.status = "审核中"
        session = _resolve_extraction_session(
            db, report, session_id=session_id, operator_id=operator_id,
        )
        return str(session.id)
    except Exception as e:
        logger.error("[Extraction] 信息提取失败: %s", e, exc_info=True)
        if db is not None:
            db.rollback()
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
        if persist_failure:
            from . import integration_idempotency

            integration_idempotency.record_session_pipeline_failure(
                session_id or task_id, str(e),
            )
            try:
                fail_task(task_id, str(e))
            except Exception:  # noqa: BLE001 — Redis 故障仅告警
                logger.warning(
                    "[Extraction] 失败状态写入 Redis 失败 task_id=%s", task_id, exc_info=True,
                )
        if raise_on_error:
            raise
        return None
    finally:
        if db is not None:
            db.close()
