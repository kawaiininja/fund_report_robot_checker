"""报告结构化数据提取编排：从 reports 路由抽出，避免路由文件继续膨胀。"""

from fastapi import HTTPException
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from ..core.config import settings
from ..core.llm_client import assert_llm_mode_allowed
from ..models.models import Report


async def extract_report_structured_data(
    report: Report,
    tasks: str | None,
    db: Session,
) -> dict:
    """单独触发/重新提取报告的结构化数据。"""
    # 零 LLM 模式硬熔断：先于 LLM_API_KEY 判空，统一 503 ZERO_LLM_MODE_ENABLED
    assert_llm_mode_allowed()

    if not settings.LLM_API_KEY:
        raise HTTPException(status_code=503, detail={"code": "LLM_NOT_CONFIGURED", "message": "LLM API Key 未配置"})

    from .extraction import (
        extract_structured_data,
        validate_extraction_data,
        enrich_sections_from_html,
    )

    raw_text = ""
    sections_dict: list[dict] = []
    report_id = str(report.id)

    # 优先从独立列读取（H-5），回退到 parsed_structure 兼容旧数据
    if report.raw_text:
        raw_text = report.raw_text
    elif report.parsed_structure:
        raw_text = report.parsed_structure.get("raw_text", "")

    # 优先复用已切分 sections（避免重解析导致 full_text 错位）
    if report.parsed_structure and isinstance(report.parsed_structure.get("sections"), list):
        sections_dict = list(report.parsed_structure["sections"])

    if not sections_dict and not raw_text and report.file_url:
        from ..core.file_safety import safe_resolve_upload_path
        try:
            file_path_obj = safe_resolve_upload_path(report.file_url)
            if file_path_obj.exists():
                from .docx_parser import detect_file_type as _detect_file_type
                from .parser import parse_pdf
                from .preprocessor import preprocess
                from .docx_preprocessor import preprocess_docx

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
    elif not sections_dict and raw_text and report.parsed_structure:
        from .docx_parser import detect_file_type as _detect_file_type
        from .preprocessor import preprocess
        from .docx_preprocessor import preprocess_docx

        source_format = report.parsed_structure.get("source_format", "pdf")
        if source_format == "docx" and report.file_url:
            from ..core.file_safety import safe_resolve_upload_path
            try:
                file_path_obj = safe_resolve_upload_path(report.file_url)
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
    sections_dict = enrich_sections_from_html(sections_dict, report.content_html)
    if not raw_text and sections_dict:
        raw_text = "\n".join(
            (s.get("full_text") or "") for s in sections_dict[:8]
        )

    task_list = tasks.split(",") if tasks else None
    result = await extract_structured_data(
        sections=sections_dict,
        raw_text=raw_text,
        tasks=task_list,
        report_type=report.report_type,
    )

    extracted_data = result.to_parsed_structure_data()
    if extracted_data:
        if not report.parsed_structure:
            report.parsed_structure = {}
        # 合并写入，避免部分任务成功时冲掉已有字段
        merged = dict(report.parsed_structure.get("extracted_data") or {})
        merged.update(extracted_data)
        report.parsed_structure["extracted_data"] = merged

        warnings = validate_extraction_data(merged)
        if warnings:
            report.parsed_structure["extraction_warnings"] = warnings

        # JSONB in-place mutation won't persist without flag_modified
        flag_modified(report, "parsed_structure")
        db.commit()
        extracted_data = merged

    return {
        "report_id": str(report.id),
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
