"""删除报告的回归测试（2026-08-20 "删除报告失败" 事故）。

根因：报告中心删除路径（report_cleanup.delete_single_report / clear_all）没有
覆盖两张后加的表——audit_skill_run（Channel L 技能运行台账）和
rule_execution_log（统一规则执行日志），它们对 report/audit_issue/audit_task
的外键在 PG 都是 NO ACTION 约束，有相关数据时删除报告直接
ForeignKeyViolation → 500「删除报告失败」。007746/040038 年报各带一条
audit_skill_run，故必现。

修复：删除前置空 rule_execution_log 的 report_id/issue_id/task_id（保留治理
日志、解除引用），并随报告删除其 audit_skill_run 台账。
"""

from __future__ import annotations

import uuid

from app.models.models import (
    AuditIssue,
    AuditSession,
    AuditSkill,
    AuditSkillRun,
    AuditSkillVersion,
    AuditTask,
    IntegrationUploadIdempotency,
    Report,
    RuleExecutionLog,
)
from app.services.report_cleanup import delete_single_report
from tests.conftest import seed_fund, seed_issue, seed_report, seed_user


def _seed_skill_run(db, report) -> AuditSkillRun:
    skill = AuditSkill(
        id=uuid.uuid4(),
        slug=f"test-skill-{uuid.uuid4().hex[:8]}",
        name="测试技能",
        description="测试",
        mode="filter",
        status="published",
    )
    db.add(skill)
    db.flush()
    version = AuditSkillVersion(
        id=uuid.uuid4(),
        skill_id=skill.id,
        version=1,
        state="published",
        title="v1",
        system_prompt="sys",
        user_prompt_template="tpl",
        config={},
    )
    db.add(version)
    db.flush()
    run = AuditSkillRun(
        id=uuid.uuid4(),
        skill_id=skill.id,
        skill_version_id=version.id,
        report_id=report.id,
        trigger="robot",
        status="succeeded",
        progress={"done": 1, "total": 1},
        result_summary={},
    )
    db.add(run)
    db.flush()
    return run


def _seed_execution_log(db, report, issue=None, task=None) -> RuleExecutionLog:
    log = RuleExecutionLog(
        id=uuid.uuid4(),
        rule_id=uuid.uuid4(),
        report_id=report.id,
        issue_id=issue.id if issue else None,
        task_id=task.id if task else None,
        execution_mode="production",
        status="pass",
        duration_ms=1,
    )
    db.add(log)
    db.flush()
    return log


def test_delete_report_with_skill_run_and_execution_log(db):
    """带 Channel L 台账 + 规则执行日志的报告可删除（事故场景复现）。"""
    user = seed_user(db, username="admin_del", role="admin")
    fund = seed_fund(db, code="007746", name="华安现金润利")
    report = seed_report(db, fund, report_type="annual")
    issue = seed_issue(db, report, title="勾稽差异")
    task = AuditTask(
        id=uuid.uuid4(),
        task_type="report",
        source_id=report.id,
        status="done",
        file_url="",
    )
    db.add(task)
    db.flush()
    skill_run = _seed_skill_run(db, report)
    log = _seed_execution_log(db, report, issue=issue, task=task)
    report_id, issue_id, skill_run_id, log_id = report.id, issue.id, skill_run.id, log.id

    result = delete_single_report(db, str(report_id), user)

    assert result["success"] is True
    assert db.query(Report).filter_by(id=report_id).count() == 0
    assert db.query(AuditIssue).filter_by(id=issue_id).count() == 0
    assert db.query(AuditSkillRun).filter_by(id=skill_run_id).count() == 0
    # 治理日志保留但外键已解除
    kept = db.query(RuleExecutionLog).filter_by(id=log_id).one()
    assert kept.report_id is None and kept.issue_id is None and kept.task_id is None


def test_delete_report_without_related_rows_still_works(db):
    """无关联数据的报告删除不回归。"""
    user = seed_user(db, username="admin_del2", role="admin")
    fund = seed_fund(db, code="040038", name="华安日日鑫")
    report = seed_report(db, fund, report_type="annual")
    report_id = report.id

    result = delete_single_report(db, str(report_id), user)

    assert result["success"] is True
    assert db.query(Report).filter_by(id=report_id).count() == 0


def test_clear_all_with_skill_runs(db):
    """clear-all 同样覆盖 audit_skill_run / rule_execution_log。"""
    from app.services.report_cleanup import clear_all_reports_and_issues

    user = seed_user(db, username="admin_del3", role="admin")
    fund = seed_fund(db, code="518880", name="华安黄金ETF")
    report = seed_report(db, fund, report_type="annual")
    issue = seed_issue(db, report)
    _seed_skill_run(db, report)
    _seed_execution_log(db, report, issue=issue)

    result = clear_all_reports_and_issues(db, user)

    assert result["success"] is True
    assert db.query(Report).count() == 0
    assert db.query(AuditSkillRun).count() == 0
    assert db.query(AuditIssue).count() == 0
    kept = db.query(RuleExecutionLog).all()
    assert kept and all(
        row.report_id is None and row.issue_id is None for row in kept
    )


# ---------------------------------------------------------------------------
# Phase 1b Task 2：新增 integration_upload_idempotency 对 report / audit_session
# 的 FK 为 NO ACTION，删除顺序必须幂等行先于 AuditSession。
# ---------------------------------------------------------------------------


def _report_with_idempotency(db, user):
    report = seed_report(db, seed_fund(db, code=uuid.uuid4().hex[:6]))
    session = AuditSession(report_id=report.id, operator=user.id)
    db.add(session)
    db.flush()
    db.add(IntegrationUploadIdempotency(
        user_id=user.id, idempotency_key=uuid.uuid4().hex, file_sha256="b" * 64,
        report_id=report.id, task_id=session.id, dispatch_state="pending",
    ))
    db.commit()
    return report


def test_delete_report_removes_idempotency_before_session(db, api_key_client):
    from app.services.report_cleanup import delete_single_report
    report = _report_with_idempotency(db, api_key_client.user)
    delete_single_report(db, str(report.id), api_key_client.user)
    assert db.get(Report, report.id) is None
    assert db.query(IntegrationUploadIdempotency).count() == 0


def test_clear_all_removes_idempotency_before_session(db, api_key_client):
    from app.services.report_cleanup import clear_all_reports_and_issues
    _report_with_idempotency(db, api_key_client.user)
    clear_all_reports_and_issues(db, api_key_client.user)
    assert db.query(IntegrationUploadIdempotency).count() == 0
    assert db.query(Report).count() == 0
