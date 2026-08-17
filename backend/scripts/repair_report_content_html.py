"""数据修复：重建被 /tmp 清理 + 重跑覆盖成空的 content_html。

背景：report 8a70393a（华安安平6个月定开债 2024年中报 修订稿）的源 DOCX
曾被 macOS 从 /tmp/audit-uploads 清除，08-16 的重新审核触发静默降级，
content_html 被空字符串覆盖、document_tree 坍塌为单节点「全文」。
（代码层修复见 audit_pipeline Stage 1 的源文件丢失保护 +
 tests/test_audit_pipeline_missing_docx_guard.py）

本脚本做两件事：
  1. 把目标目录中的源 DOCX 复制回 report.file_url 指向的上传路径，
     让后续重跑/重新审核能拿到原文件。
  2. 用与 audit_pipeline Stage 2.5 完全相同的调用重建
     raw_text / content_html / document_tree / total_chars / total_sections，
     其余 parsed_structure 键（extracted_data、extraction_output 等）原样保留。

用法（必须从 backend/ 目录运行）：
    PYTHONPATH=src python3 -m scripts.repair_report_content_html \
        --report-id 8a70393a-6e21-41a5-8794-d17b59c147e1 \
        --source-docx "/path/to/报告.docx"
"""

import argparse
import shutil
import sys

from app.core.database import SessionLocal
from app.core.file_safety import safe_resolve_upload_path
from app.models.models import Report
from app.services.audit_pipeline import _build_document_tree
from app.services.docx_html_converter import convert_docx_to_html
from app.services.docx_preprocessor import preprocess_docx


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--report-id", required=True)
    parser.add_argument("--source-docx", required=True)
    args = parser.parse_args()

    db = SessionLocal()
    try:
        report = db.query(Report).filter(Report.id == args.report_id).first()
        if not report:
            print(f"ERROR: report 不存在: {args.report_id}")
            return 1
        if not report.file_url:
            print("ERROR: report.file_url 为空")
            return 1

        # 1. 恢复上传文件
        dest = safe_resolve_upload_path(report.file_url)
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(args.source_docx, dest)
        print(f"已恢复上传文件: {dest}")

        # 2. 与 audit_pipeline Stage 2.5 相同的重建路径
        structured = preprocess_docx(str(dest), str(report.id))
        raw_text = ""
        for sec in structured.sections:
            raw_text += (sec.full_text or "") + "\n"
        document_tree = _build_document_tree(structured.sections)
        content_html = convert_docx_to_html(str(dest), structured.sections)
        if not content_html.strip():
            print("ERROR: 转换结果为空，拒绝写入（同 pipeline 保护）")
            return 1

        report.raw_text = raw_text
        report.content_html = content_html
        parsed = dict(report.parsed_structure or {})
        parsed["document_tree"] = list(document_tree)
        parsed["total_chars"] = structured.metadata.get("total_chars", 0)
        parsed["total_sections"] = len(structured.sections)
        report.parsed_structure = parsed
        db.commit()

        print(
            f"修复完成: sections={len(structured.sections)}, "
            f"tree_nodes={len(document_tree)}, "
            f"raw_text={len(raw_text)} chars, content_html={len(content_html)} chars"
        )
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
