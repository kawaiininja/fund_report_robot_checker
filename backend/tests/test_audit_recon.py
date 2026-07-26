"""审计报告勾稽：scope="audit"，复用 ReconAuditReportRule。"""
from contextlib import contextmanager

from sqlalchemy.orm import sessionmaker

import app.core.database as database_module
from app.models.models import ReconAuditReportRule, UFAFieldValue, UFAReconciliationResult, UFAReconciliationRun
from app.services.ufa.audit_recon import run_audit_reconciliation
from app.services.ufa.audit_service import AUDIT_CATEGORY
from app.services.ufa.rules_manager import get_ufa_rules_manager
from tests.test_audit_service import _make_report_with_run


@contextmanager
def _reload_rules(db):
    """规则管理器缓存快照；测试间若规则表变化需触发重载并恢复旧快照。"""
    original_session_local = database_module.SessionLocal
    test_session_local = sessionmaker(autocommit=False, autoflush=False, bind=db.bind)
    database_module.SessionLocal = test_session_local
    manager = get_ufa_rules_manager()
    old_snapshot = manager._snapshot
    try:
        manager.reload()
        yield
    finally:
        database_module.SessionLocal = original_session_local
        manager._snapshot = old_snapshot


def _seed_audit_fields(db, report, run):
    for key, raw, num in [
        ("审计报告_7.1 资产负债表_货币资金_本年度", "1000", 1000.0),
        ("7.1 资产负债表_货币资金_本年度", "1000", 1000.0),
    ]:
        db.add(UFAFieldValue(
            run_id=run.id, report_id=report.id, category=AUDIT_CATEGORY if key.startswith("审计报告_") else "年报",
            ufa_address=key, label=key, raw_value=raw, numeric_value=num,
        ))
    db.commit()


class TestRunAuditReconciliation:
    def test_pass_and_store_scope(self, db):
        report, run = _make_report_with_run(db)
        _seed_audit_fields(db, report, run)
        db.add(ReconAuditReportRule(
            rule_no="S-001",
            formula="审计报告_7.1 资产负债表_货币资金_本年度 = 7.1 资产负债表_货币资金_本年度",
        ))
        db.commit()

        with _reload_rules(db):
            summary = run_audit_reconciliation(db, report, run)
        assert summary is not None
        assert summary["rules_total"] == 1 and summary["rules_passed"] == 1

        recon_run = db.query(UFAReconciliationRun).filter_by(extract_run_id=run.id, scope="audit").one()
        result = db.query(UFAReconciliationResult).filter_by(run_id=recon_run.id).one()
        assert result.status == "pass"

    def test_mismatch_fails(self, db):
        report, run = _make_report_with_run(db)
        db.add(UFAFieldValue(run_id=run.id, report_id=report.id, category=AUDIT_CATEGORY,
                             ufa_address="审计报告_7.1 资产负债表_货币资金_本年度", label="x", raw_value="1000", numeric_value=1000.0))
        db.add(UFAFieldValue(run_id=run.id, report_id=report.id, category="年报",
                             ufa_address="7.1 资产负债表_货币资金_本年度", label="x", raw_value="999", numeric_value=999.0))
        db.add(ReconAuditReportRule(rule_no="S-002", formula="审计报告_7.1 资产负债表_货币资金_本年度 = 7.1 资产负债表_货币资金_本年度"))
        db.commit()

        with _reload_rules(db):
            summary = run_audit_reconciliation(db, report, run)
        assert summary["rules_failed"] == 1

    def test_no_fields_returns_none(self, db):
        report, run = _make_report_with_run(db)
        assert run_audit_reconciliation(db, report, run) is None

    def test_no_rules_returns_none(self, db, monkeypatch):
        report, run = _make_report_with_run(db)
        _seed_audit_fields(db, report, run)
        # 规则管理器单例可能已被前序测试加载真实 DB 规则，须显式置空
        manager = get_ufa_rules_manager()
        monkeypatch.setattr(manager, "get_reconciliation_rules", lambda scope: [])
        assert run_audit_reconciliation(db, report, run) is None

    def test_replace_semantics(self, db):
        report, run = _make_report_with_run(db)
        _seed_audit_fields(db, report, run)
        db.add(ReconAuditReportRule(rule_no="S-003", formula="审计报告_7.1 资产负债表_货币资金_本年度 = 7.1 资产负债表_货币资金_本年度"))
        db.commit()
        with _reload_rules(db):
            run_audit_reconciliation(db, report, run)
            run_audit_reconciliation(db, report, run)
        assert db.query(UFAReconciliationRun).filter_by(extract_run_id=run.id, scope="audit").count() == 1
