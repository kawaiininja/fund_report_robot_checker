"""单通道模式（仅 fund_extractor）端到端测试。

验证目标：
1. 主路径（run_extract_pipeline mock）正常提取 → 钩稽规则执行 → issue 生成
2. 空字段场景 → 生成 warning issue 而非崩溃
3. 管道异常（ValueError）→ 软失败生成 warning issue
4. 无 rules_dir → 软失败生成 warning issue（重构后行为）

这些测试在重构前后均应通过（测试 1-2），
测试 3-4 验证重构后的软失败行为。
"""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path
from unittest.mock import patch

import pytest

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


def _make_share_fields() -> list[ExtractedField]:
    """构造份额变动字段（SHARE-001 规则会失败：100+20-10=110≠105）。"""
    return [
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
    ]


def _make_holder_fields() -> list[ExtractedField]:
    """构造持有人比例字段（HOLDER-001 规则会失败：60+39=99≠100）。"""
    return [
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


def _make_nav_fields() -> list[ExtractedField]:
    """构造净值表现字段（NAV-001 规则会通过：5-3=2=2）。"""
    return [
        ExtractedField(
            table_name="3.2.1 基金份额净值增长率及同期业绩比较基准",
            item="净值增长率",
            period="本年度",
            raw_value="5.00",
            numeric_value=Decimal("5"),
            ufa="NAV_GROWTH",
        ),
        ExtractedField(
            table_name="3.2.1 基金份额净值增长率及同期业绩比较基准",
            item="业绩比较基准收益率",
            period="本年度",
            raw_value="3.00",
            numeric_value=Decimal("3"),
            ufa="NAV_BENCHMARK",
        ),
        ExtractedField(
            table_name="3.2.1 基金份额净值增长率及同期业绩比较基准",
            item="净值增长率减业绩比较基准收益率",
            period="本年度",
            raw_value="2.00",
            numeric_value=Decimal("2"),
            ufa="NAV_DIFF",
        ),
    ]


def _all_fields() -> list[ExtractedField]:
    return [*_make_share_fields(), *_make_holder_fields(), *_make_nav_fields()]


def _make_pipeline_result(fields: list[ExtractedField]) -> PipelineExtractionResult:
    return PipelineExtractionResult(
        fields=fields,
        summary={"tables_found": 3, "tables_named": 3, "fields_extracted": len(fields), "store_count": len(fields)},
        errors=[],
    )


@pytest.fixture()
def _rules_dir(monkeypatch):
    """设置临时 UFA_RULES_DIR 使主路径条件满足。"""
    from app.core.config import settings
    monkeypatch.setattr(settings, "UFA_RULES_DIR", str(Path(__file__).resolve().parents[2] / "docs" / "rule_engine"))
    yield


@pytest.fixture()
def _no_rules_dir(monkeypatch):
    """清空 UFA_RULES_DIR。"""
    from app.core.config import settings
    monkeypatch.setattr(settings, "UFA_RULES_DIR", "")
    yield


@pytest.fixture()
def _docx_path(tmp_path: Path) -> Path:
    """创建最小 DOCX 文件（内容不重要，主路径 mock 不会真正读取）。"""
    from docx import Document
    path = tmp_path / "test_report.docx"
    doc = Document()
    doc.add_paragraph("测试报告")
    doc.save(str(path))
    return path


class TestSingleChannelNormalExtraction:
    """测试 1：主路径正常提取 → 钩稽规则执行 → issue 生成。"""

    def test_normal_extraction_generates_issues(self, db, _rules_dir, _docx_path):
        fund = seed_fund(db, code="040001", name="测试基金")
        report = seed_report(db, fund=fund, report_type="年报")

        with patch(
            "app.services.channel_u_service.run_extract_pipeline",
            return_value=_make_pipeline_result(_all_fields()),
        ):
            result = run_channel_u(db=db, report=report, file_path=_docx_path)
        db.commit()

        assert result is not None
        assert result.summary["fields_persisted"] == len(_all_fields())

        rule_codes = {issue.rule_code for issue in result.issues if issue.severity != "info"}
        assert "UFA-SHARE-001" in rule_codes, f"UFA-SHARE-001 未触发，got: {rule_codes}"
        assert "UFA-HOLDER-001" in rule_codes, f"UFA-HOLDER-001 未触发，got: {rule_codes}"
        # UFA-NAV-001 (5-3=2=2) 应通过，不产生 issue
        assert "UFA-NAV-001" not in rule_codes

        # 验证持久化
        assert db.query(UFAExtractionRun).count() == 1
        assert db.query(UFAFieldValue).count() == len(_all_fields())
        assert db.query(UFAReconciliationRun).count() >= 1

        extract_run = db.query(UFAExtractionRun).one()
        assert extract_run.summary.get("engine") == "extract_pipeline"

    def test_extraction_summary_engine_tag(self, db, _rules_dir, _docx_path):
        """验证 summary 中 engine 标记为 extract_pipeline（非 legacy）。"""
        fund = seed_fund(db, code="040001", name="测试基金")
        report = seed_report(db, fund=fund, report_type="年报")

        with patch(
            "app.services.channel_u_service.run_extract_pipeline",
            return_value=_make_pipeline_result(_all_fields()),
        ):
            result = run_channel_u(db=db, report=report, file_path=_docx_path)
        db.commit()

        extract_run = db.query(UFAExtractionRun).one()
        assert extract_run.summary["engine"] == "extract_pipeline"
        assert "legacy" not in extract_run.summary.get("engine", "")


class TestSingleChannelEmptyFields:
    """测试 2：管道返回空字段 → 生成 warning issue 而非崩溃。

    重构前：空字段时降级到 FundDataRuleExtractor（此测试 xfail）
    重构后：软失败生成 UFA-EXTRACT-002 warning issue
    """

    def test_empty_fields_generates_warning(self, db, _rules_dir, _docx_path):
        fund = seed_fund(db, code="040001", name="测试基金")
        report = seed_report(db, fund=fund, report_type="年报")

        with patch(
            "app.services.channel_u_service.run_extract_pipeline",
            return_value=_make_pipeline_result([]),
        ):
            result = run_channel_u(db=db, report=report, file_path=_docx_path)
        db.commit()

        assert result is not None
        # 空字段应产生 UFA-EXTRACT-002 warning
        rule_codes = {issue.rule_code for issue in result.issues}
        assert "UFA-EXTRACT-002" in rule_codes, f"UFA-EXTRACT-002 未触发，got: {rule_codes}"

        # 持久化验证
        assert db.query(UFAExtractionRun).count() == 1
        assert db.query(UFAFieldValue).count() == 0


class TestSingleChannelPipelineError:
    """测试 3：管道抛 ValueError（基金不在白名单）→ 软失败生成 warning issue。

    重构前：ValueError 被捕获后降级到 FundDataRuleExtractor（此测试 xfail）
    重构后：软失败生成 UFA-EXTRACT-001 warning issue
    """

    def test_value_error_soft_failure(self, db, _rules_dir, _docx_path):
        fund = seed_fund(db, code="UNKNOWN", name="未知基金")
        report = seed_report(db, fund=fund, report_type="年报")

        with patch(
            "app.services.channel_u_service.run_extract_pipeline",
            side_effect=ValueError("基金代码不在白名单中: UNKNOWN"),
        ):
            result = run_channel_u(db=db, report=report, file_path=_docx_path)
        db.commit()

        assert result is not None
        # 应生成提取异常 warning issue
        rule_codes = {issue.rule_code for issue in result.issues}
        assert "UFA-EXTRACT-001" in rule_codes, f"UFA-EXTRACT-001 未触发，got: {rule_codes}"

        # 持久化验证
        assert db.query(UFAExtractionRun).count() == 1
        extract_run = db.query(UFAExtractionRun).one()
        assert extract_run.status == "partial"


class TestSingleChannelNoRulesDir:
    """测试 4：无 rules_dir → 软失败生成 warning issue（重构后行为）。

    重构前：降级到 FundDataRuleExtractor（此测试 xfail）
    重构后：软失败，生成 warning issue
    """

    def test_no_rules_dir_soft_failure(self, db, _no_rules_dir, _docx_path):
        fund = seed_fund(db, code="040001", name="测试基金")
        report = seed_report(db, fund=fund, report_type="年报")

        # 重构后，无 rules_dir 时应软失败而非降级
        # 此测试在重构后会通过
        result = run_channel_u(db=db, report=report, file_path=_docx_path)
        db.commit()

        assert result is not None
        # 应生成提取异常或未提取到数据 warning issue
        rule_codes = {issue.rule_code for issue in result.issues}
        assert rule_codes & {"UFA-EXTRACT-001", "UFA-EXTRACT-002"}, (
            f"期望 UFA-EXTRACT-001 或 UFA-EXTRACT-002，got: {rule_codes}"
        )
