from fund_extraction.merger import merge_documents
from fund_extraction.models import BasicInfo, DocumentExtractionResult, ShareChangeRow


def test_merge_share_conflict_prefers_rule():
    rule = DocumentExtractionResult(
        file_path="/a.docx",
        source="rule",
        share_changes=[
            ShareChangeRow(
                fund_code="040001",
                begin_share="100.00",
                end_share="200.00",
            )
        ],
    )
    llm = DocumentExtractionResult(
        file_path="/a.docx",
        source="llm",
        share_changes=[
            ShareChangeRow(
                fund_code="040001",
                begin_share="999.00",
                end_share="200.00",
            )
        ],
    )
    merged, conflicts = merge_documents(rule, llm)
    assert merged.share_changes[0].begin_share == "100.00"
    assert any(c.get("field") == "begin_share" for c in conflicts)


def test_merge_basic_agreed():
    rule = DocumentExtractionResult(
        file_path="/a.docx",
        basic_info=BasicInfo(fund_code="040001", fund_name="测试基金"),
    )
    llm = DocumentExtractionResult(
        file_path="/a.docx",
        basic_info=BasicInfo(fund_code="040001", fund_name="测试基金"),
    )
    merged, conflicts = merge_documents(rule, llm)
    assert merged.basic_info.fund_code == "040001"
    assert not conflicts
