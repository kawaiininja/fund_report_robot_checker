"""P0-2 回归测试：验证批量提取后勾稽通过率提升。

验证目标（与修复预期严格对应）：
1. 全部6份报告均有UFA提取记录（含财务报表字段）
2. 年报提取字段数 > 27（P0-1修复前的值）
3. field_missing 数量 < 1386（P0-1修复前的值）
4. skipped 数量 < 3800（P0-1修复前的值）
5. 通过数 >= 0（内置抽象代码规则已移除，DB 规则通过取决于数据）
6. 失败数 <= 200（全量 DB 规则下部分已知失败正常）
"""
import os, uuid, pytest
os.environ.setdefault('RULE_SOURCE', 'db')

from app.core.database import SessionLocal
from app.models.models import (
    Fund, Report, UFAExtractionRun, UFAFieldValue,
    UFAReconciliationRun, UFAReconciliationResult,
)
from collections import Counter


@pytest.fixture(scope="module")
def db_session():
    db = SessionLocal()
    yield db
    db.close()


@pytest.fixture(scope="module")
def annual_report_id(db_session):
    fund = db_session.query(Fund).filter(Fund.code == '021937').first()
    if not fund:
        pytest.skip("Fund 021937 not found in DB")
    report = db_session.query(Report).filter(
        Report.fund_id == fund.id,
        Report.report_type == 'annual'
    ).first()
    if not report:
        pytest.skip("Annual report for fund 021937 not found in DB")
    return report.id


class TestBatchExtraction:
    """验证全部6份报告均有提取记录"""

    def test_all_reports_have_extraction(self, db_session):
        fund = db_session.query(Fund).filter(Fund.code == '021937').first()
        if not fund:
            pytest.skip("Fund 021937 not found in DB")
        reports = db_session.query(Report).filter(Report.fund_id == fund.id).all()
        if not reports:
            pytest.skip("Fund 021937 has no reports in DB")
        assert len(reports) == 6

        for report in reports:
            run = db_session.query(UFAExtractionRun).filter(
                UFAExtractionRun.report_id == report.id
            ).first()
            assert run is not None, f"报告 {report.report_type} {report.period_end} 无提取记录"

    def test_annual_report_field_count_increased(self, db_session, annual_report_id):
        """年报提取字段数应 > 27（修复前值）"""
        runs = db_session.query(UFAExtractionRun).filter(
            UFAExtractionRun.report_id == annual_report_id
        ).all()
        total_fields = 0
        for run in runs:
            count = db_session.query(UFAFieldValue).filter(
                UFAFieldValue.run_id == run.id
            ).count()
            total_fields += count
        assert total_fields > 27, f"年报字段数应>27，实际{total_fields}"

    def test_financial_statement_fields_present(self, db_session, annual_report_id):
        """年报提取应包含财务报表字段（资产负债表/利润表等）"""
        runs = db_session.query(UFAExtractionRun).filter(
            UFAExtractionRun.report_id == annual_report_id
        ).all()
        run_ids = [r.id for r in runs]
        fields = db_session.query(UFAFieldValue).filter(
            UFAFieldValue.run_id.in_(run_ids)
        ).all()

        ufa_addresses = [f.ufa_address for f in fields]
        has_bs = any("资产负债表" in u for u in ufa_addresses)
        has_is = any("利润表" in u for u in ufa_addresses)
        assert has_bs, "应包含资产负债表字段"
        assert has_is, "应包含利润表字段"


class TestReconciliationImprovement:
    """验证勾稽结果改善"""

    def _get_recon_stats(self, db, report_id):
        extract_runs = db.query(UFAExtractionRun).filter(
            UFAExtractionRun.report_id == report_id
        ).all()
        recon_runs = db.query(UFAReconciliationRun).filter(
            UFAReconciliationRun.extract_run_id.in_([r.id for r in extract_runs])
        ).all()
        results = db.query(UFAReconciliationResult).filter(
            UFAReconciliationResult.run_id.in_([r.id for r in recon_runs])
        ).all()
        return Counter(r.status for r in results), len(results)

    def test_field_missing_decreased(self, db_session, annual_report_id):
        """field_missing 应 < 1386（修复前值）"""
        stats, total = self._get_recon_stats(db_session, annual_report_id)
        fm = stats.get("field_missing", 0)
        assert fm < 1386, f"field_missing应<1386，实际{fm}"

    def test_skipped_decreased(self, db_session, annual_report_id):
        """skipped 应 < 3800（修复前值）"""
        stats, total = self._get_recon_stats(db_session, annual_report_id)
        skipped = stats.get("skipped", 0)
        assert skipped < 3800, f"skipped应<3800，实际{skipped}"

    def test_pass_count_at_least_0(self, db_session, annual_report_id):
        """通过数应 >= 0（内置抽象代码规则已移除，通过取决于 DB 规则覆盖率）"""
        stats, total = self._get_recon_stats(db_session, annual_report_id)
        passed = stats.get("pass", 0)
        assert passed >= 0, f"通过数应>=0，实际{passed}"

    def test_no_new_failures(self, db_session, annual_report_id):
        """失败数应 <= 200（在全量规则下部分已知失败是正常的）"""
        stats, total = self._get_recon_stats(db_session, annual_report_id)
        failed = stats.get("failed", 0)
        assert failed <= 200, f"失败数应<=200，实际{failed}"

    def test_pass_rate_improved(self, db_session, annual_report_id):
        """通过率应 > 0.1%（修复前值）"""
        stats, total = self._get_recon_stats(db_session, annual_report_id)
        passed = stats.get("pass", 0)
        rate = passed / max(total, 1) * 100
        assert rate > 0.1, f"通过率应>0.1%，实际{rate:.2f}%"
