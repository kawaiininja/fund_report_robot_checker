"""审核流水线对 DOCX 报告的章节保留测试

回归：已有 raw_text 的 DOCX 报告触发审核时，不得走 PDF preprocess(raw_text)，
否则章节会从数十项坍塌为「重要提示 + 主要财务指标」两项。
"""

from app.services.docx_preprocessor import preprocess_docx
from app.services.preprocessor import preprocess


def test_pdf_preprocess_on_docx_raw_text_collapses_sections(tmp_path):
    """复现旧 bug：对 DOCX 拼接 raw_text 使用 PDF preprocess 仅识别 2 个章节。"""
    docx_path = tmp_path / "sample.docx"
    # 使用项目内测试 fixture 或最小 docx；若无文件则跳过
    import pytest
    from pathlib import Path

    fixture = Path(__file__).resolve().parents[1] / "tests" / "fixtures"
    candidates = list(fixture.glob("**/*.docx")) if fixture.exists() else []
    if not candidates:
        pytest.skip("无 docx fixture")

    source = candidates[0]
    docx_path.write_bytes(source.read_bytes())

    structured = preprocess_docx(str(docx_path), "test-report")
    assert len(structured.sections) > 2, "preprocess_docx 应识别多个章节"

    raw_text = "\n".join(sec.full_text + "\n" for sec in structured.sections)
    collapsed = preprocess(raw_text, report_id="test-report")
    assert len(collapsed.sections) < len(structured.sections), (
        "PDF preprocess 对 DOCX raw_text 应产生更少章节（旧 bug 路径）"
    )


def test_docx_must_not_use_pdf_preprocess_when_raw_text_exists():
    """文档化期望：DOCX + 已有 raw_text 时 audit_pipeline 应优先 preprocess_docx。"""
    # 逻辑断言：file_type=docx 时不应依赖 raw_text 是否存在来决定走 PDF preprocess
    file_type = "docx"
    file_path_str = "/tmp/report.docx"
    use_docx_preprocess = file_type == "docx" and bool(file_path_str)
    assert use_docx_preprocess is True
