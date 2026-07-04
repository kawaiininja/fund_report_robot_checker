"""Channel U 服务测试 — 单通道模式。

原测试依赖降级路径（FundDataRuleExtractor），重构后改为 mock run_extract_pipeline。
验证提取结果持久化与钩稽 issue 生成。
"""

from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

from app.models.models import (
    UFAExtractionRun,
    UFAFieldValue,
    UFAReconciliationResult,
    UFAReconciliationRun,
)
from app.services.channel_u_service import run_channel_u
from app.services.ufa.address import ExtractedField
from app.services.ufa.extract_pipeline_service import PipelineExtractionResult
from tests.conftest import seed_fund, seed_report


def _make_pipeline_result() -> PipelineExtractionResult:
    """构造份额变动 + 持有人结构字段（SHARE-001 和 HOLDER-001 会失败）。"""
    fields = [
        ExtractedField(
            table_name="10 开放式基金份额变动",
            item="报告期期初基金份额总额",
            period="本年度",
            raw_value="100.00",
            numeric_value=Decimal("100"),
            ufa="SHARE_BEGIN",
        ),
        ExtractedField(
            table_name="10 开放式基金份额变动",
            item="期间基金总申购份额",
            period="本年度",
            raw_value="20.00",
            numeric_value=Decimal("20"),
            ufa="SHARE_SUB",
        ),
        ExtractedField(
            table_name="10 开放式基金份额变动",
            item="期间基金总赎回份额",
            period="本年度",
            raw_value="10.00",
            numeric_value=Decimal("10"),
            ufa="SHARE_RED",
        ),
        ExtractedField(
            table_name="10 开放式基金份额变动",
            item="报告期期末基金份额总额",
            period="本年度",
            raw_value="105.00",
            numeric_value=Decimal("105"),
            ufa="SHARE_END",
        ),
        ExtractedField(
            table_name="9.1 期末基金份额持有人户数及持有人结构",
            item="机构投资者持有比例",
            period="本年度",
            raw_value="60.00",
            numeric_value=Decimal("60"),
            ufa="HOLDER_INST_RATIO",
        ),
        ExtractedField(
            table_name="9.1 期末基金份额持有人户数及持有人结构",
            item="个人投资者持有比例",
            period="本年度",
            raw_value="39.00",
            numeric_value=Decimal("39"),
            ufa="HOLDER_IND_RATIO",
        ),
    ]
    return PipelineExtractionResult(
        fields=fields,
        summary={"tables_found": 2, "tables_named": 2, "fields_extracted": len(fields), "store_count": len(fields)},
        errors=[],
    )


def test_channel_u_persists_runs_and_returns_issues(db, tmp_path, monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings, "UFA_RULES_DIR", str(Path(__file__).resolve().parents[2].parent / "docs"))

    fund = seed_fund(db, code="040001", name="华安策略优选混合")
    report = seed_report(db, fund=fund, report_type="年报")

    # 创建最小 DOCX（内容不重要，主路径 mock 不会真正读取）
    from docx import Document
    docx_path = tmp_path / "test.docx"
    doc = Document()
    doc.add_paragraph("测试报告")
    doc.save(str(docx_path))

    with patch(
        "app.services.channel_u_service.run_extract_pipeline",
        return_value=_make_pipeline_result(),
    ):
        result = run_channel_u(db=db, report=report, file_path=docx_path)
    db.commit()

    assert result is not None
    assert len(result.issues) >= 2
    assert {issue.rule_code for issue in result.issues} >= {"UFA-SHARE-001", "UFA-HOLDER-001"}

    assert db.query(UFAExtractionRun).count() == 1
    assert db.query(UFAFieldValue).count() > 0
    assert db.query(UFAReconciliationRun).count() >= 1
    failed_results = db.query(UFAReconciliationResult).filter(
        UFAReconciliationResult.status == "failed"
    ).all()
    assert {row.rule_code for row in failed_results} >= {"UFA-SHARE-001", "UFA-HOLDER-001"}
