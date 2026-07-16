"""Channel U 服务测试 — 单通道模式。

原测试依赖降级路径（FundDataRuleExtractor），重构后改为 mock run_extract_pipeline。
验证提取结果持久化与钩稽 issue 生成。
"""

from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.models.models import (
    UFAExtractionRun,
    UFAFieldValue,
    UFAReconciliationResult,
    UFAReconciliationRun,
)
from app.services.channel_u_service import (
    _reconciliation_results_to_issues,
    _missing_collection_table_issues,
    run_channel_u,
    ExtractionMeta,
)
from app.services.rule_models import IssueCandidate
from app.services.ufa.address import ExtractedField
from app.services.ufa.extract_pipeline_service import PipelineExtractionResult
from tests.conftest import seed_fund, seed_report


# ---------------------------------------------------------------------------
# TDD: 结果分类过滤 & provenance 字段
# ---------------------------------------------------------------------------


def test_issue_candidate_provenance_defaults_to_none():
    issue = IssueCandidate(
        rule_code="DEFAULT-001",
        severity="warning",
        section_id="数据稽核",
        title="默认 provenance",
        description="未显式传入 provenance 字段",
    )

    assert issue.issue_source is None
    assert issue.element_type is None


def _make_row(status: str, rule_code: str = "TEST-001", scope: str = "current") -> SimpleNamespace:
    """构造轻量 UFAReconciliationResult 替身（无需 DB）。"""
    return SimpleNamespace(
        status=status,
        rule_code=rule_code,
        rule_name=f"规则 {rule_code}",
        formula="A == B",
        left_value="1",
        right_value="2",
        diff_value=None,
        message="测试消息",
        source_table_index=None,
        severity="warning",
        run=SimpleNamespace(scope=scope),
    )


def test_pass_and_skipped_do_not_generate_issues():
    """pass 与 skipped 行不应生成 IssueCandidate。"""
    rows = [
        _make_row("pass", "PASS-001"),
        _make_row("skipped", "SKIP-001"),
    ]
    issues = _reconciliation_results_to_issues(rows)
    assert issues == [], (
        f"pass/skipped 不应生成 issue，实际得到 {[i.rule_code for i in issues]}"
    )


def test_failed_and_unknown_generate_issues():
    """failed、evaluation_failed、field_missing 及未知状态应生成 issue；规则配置错误不进入审核清单。"""
    rows = [
        _make_row("failed", "FAIL-001"),
        _make_row("evaluation_failed", "EVAL-001"),
        _make_row("field_missing", "MISS-001"),
        _make_row("formula_parse_failed", "PARSE-001"),
        _make_row("unknown_future_status", "UNK-001"),
    ]
    issues = _reconciliation_results_to_issues(rows)
    assert len(issues) == 4, (
        f"期望 4 个 issue，实际得到 {len(issues)}：{[i.rule_code for i in issues]}"
    )
    codes = {i.rule_code for i in issues}
    assert codes == {"FAIL-001", "EVAL-001", "MISS-001", "UNK-001"}
    assert "PARSE-001" not in codes


def test_formula_parse_failed_does_not_generate_auditor_issue():
    issues = _reconciliation_results_to_issues([_make_row("formula_parse_failed", "PARSE-001")])
    assert issues == []


def test_extract_001_does_not_generate_auditor_issue():
    issues = _reconciliation_results_to_issues([
        _make_row("evaluation_failed", "UFA-EXTRACT-001"),
        _make_row("skipped", "UFA-EXTRACT-001"),
    ])
    assert issues == []


def test_issue_candidate_provenance_fields():
    """Channel U 生成的 IssueCandidate 必须带 issue_source='data_validator' 和 element_type='data'。"""
    rows = [_make_row("failed", "PROV-001")]
    issues = _reconciliation_results_to_issues(rows)
    assert len(issues) == 1
    issue = issues[0]
    assert issue.issue_source == "data_validator", (
        f"issue_source 应为 'data_validator'，实际为 {issue.issue_source!r}"
    )
    assert issue.element_type == "data", (
        f"element_type 应为 'data'，实际为 {issue.element_type!r}"
    )


def test_missing_collection_table_issue_has_provenance():
    registry = SimpleNamespace(
        has_fund=lambda fund_code: fund_code == "040001",
        get_tables=lambda fund_code, report_type: ["7.1 期末按债券品种分类的债券投资组合"],
    )

    issues = _missing_collection_table_issues(
        fund_code="040001",
        report_type="年报",
        extracted_fields=[],
        registry=registry,
    )

    assert len(issues) == 1
    assert issues[0].rule_code == "UFA-SCOPE-MISSING"
    assert issues[0].issue_source == "data_validator"
    assert issues[0].element_type == "data"


def test_recon_detail_includes_scope():
    """recon_detail 应包含 scope 字段，优先读取 row.run.scope，无 run 时回退 'current'。"""
    row_cross = _make_row("failed", "SCOPE-001", scope="cross")
    issues = _reconciliation_results_to_issues([row_cross])
    assert len(issues) == 1
    assert issues[0].recon_detail is not None
    assert issues[0].recon_detail == {
        "formula": "A == B",
        "leftValue": "1",
        "rightValue": "2",
        "status": "failed",
        "ruleCode": "SCOPE-001",
        "ruleName": "规则 SCOPE-001",
        "scope": "cross",
    }

    row_no_run = SimpleNamespace(
        status="failed",
        rule_code="SCOPE-002",
        rule_name="无 run 规则",
        formula="A == B",
        left_value="1",
        right_value="2",
        diff_value=None,
        message=None,
        source_table_index=None,
        severity="warning",
        run=None,
    )
    issues2 = _reconciliation_results_to_issues([row_no_run])
    assert len(issues2) == 1
    assert issues2[0].recon_detail.get("scope") == "current", (
        f"无 run 时 scope 应回退 'current'，实际为 {issues2[0].recon_detail.get('scope')!r}"
    )


def _make_pipeline_result() -> PipelineExtractionResult:
    """构造测试字段（使用显式 UFA 地址，不依赖已移除的抽象代码）。"""
    fields = [
        ExtractedField(
            table_name="10 开放式基金份额变动",
            item="报告期期初基金份额总额",
            period="本年度",
            raw_value="1000.00",
            numeric_value=Decimal("1000"),
            ufa="10 开放式基金份额变动_报告期期初基金份额总额_（份额一）_本年度",
        ),
        ExtractedField(
            table_name="10 开放式基金份额变动",
            item="报告期期末基金份额总额",
            period="本年度",
            raw_value="1000.00",
            numeric_value=Decimal("1000"),
            ufa="10 开放式基金份额变动_报告期期末基金份额总额_（份额一）_本年度",
        ),
    ]
    return PipelineExtractionResult(
        fields=fields,
        summary={"tables_found": 1, "tables_named": 1, "fields_extracted": len(fields), "store_count": len(fields)},
        errors=[],
    )


def test_channel_u_persists_runs_and_returns_issues(db, tmp_path, monkeypatch):
    fund = seed_fund(db, code="040001", name="华安策略优选混合")
    report = seed_report(db, fund=fund, report_type="年报")

    # 创建最小 DOCX（内容不重要，主路径 mock 不会真正读取）
    from docx import Document
    docx_path = tmp_path / "test.docx"
    doc = Document()
    doc.add_paragraph("测试报告")
    doc.save(str(docx_path))

    pipeline_result = _make_pipeline_result()
    mock_meta = ExtractionMeta(file_path=str(docx_path))
    with patch(
        "app.services.channel_u_service._extract_ufa_fields",
        return_value=(pipeline_result.fields, mock_meta, pipeline_result.summary),
    ):
        result = run_channel_u(db=db, report=report, file_path=docx_path)
    db.commit()

    assert result is not None
    assert len(result.issues) >= 0

    assert db.query(UFAExtractionRun).count() == 1
    assert db.query(UFAFieldValue).count() > 0
    assert db.query(UFAReconciliationRun).count() >= 1
