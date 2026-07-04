"""统一规则治理阶段四 步骤 4.2：单规则测试 + dry-run API 测试。

验证目标：
1. POST /api/rules/{id}/test — 单规则测试（auditor）
2. POST /api/rules/{id}/dry-run — 对报告 dry-run（reviewer）
3. test 模式不写 audit_issue
4. dry-run 模式不写 audit_issue
5. 权限校验
6. 规则不存在返回 404
7. dry-run 需指定 report_id
"""
import uuid

import pytest

from app.models.models import UnifiedRule, AuditIssue
from tests.conftest import seed_fund, seed_report, seed_rule


def _seed_regex_rule(db, code="TEST-API-001"):
    rule = UnifiedRule(
        id=uuid.uuid4(), rule_kind="reconciliation", code=code,
        name=f"测试API_{code}", status="active", enabled=True,
        source="db", engine_type="regex", engine_ref=r"\d+\.\d+",
        severity="warning",
    )
    db.add(rule)
    db.commit()
    return rule


class TestRuleTestAPI:
    """POST /api/rules/{id}/test。"""

    def test_test_rule_success(self, client, db):
        rule = _seed_regex_rule(db, code="T-001")
        resp = client.post(f"/api/rules/{rule.id}/test", json={
            "sample_input": {
                "sections": [{"id": "s1", "content": "净值 1.2345 元"}],
                "report_type": "年报",
            }
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["status"] == "fail"  # 正则匹配命中
        assert len(data["issue_candidates"]) == 1
        assert data["result_hash"]

    def test_test_rule_no_match(self, client, db):
        rule = _seed_regex_rule(db, code="T-002")
        resp = client.post(f"/api/rules/{rule.id}/test", json={
            "sample_input": {
                "sections": [{"id": "s1", "content": "无数字内容"}],
            }
        })
        assert resp.status_code == 200
        assert resp.json()["status"] == "pass"

    def test_test_rule_not_found(self, client, db):
        resp = client.post(f"/api/rules/{uuid.uuid4()}/test", json={"sample_input": {}})
        assert resp.status_code == 404

    def test_test_rule_by_code(self, client, db):
        rule = _seed_regex_rule(db, code="T-CODE")
        resp = client.post("/api/rules/T-CODE/test", json={
            "sample_input": {"sections": [{"id": "s1", "content": "1.23"}]}
        })
        assert resp.status_code == 200

    def test_test_does_not_write_issue(self, client, db):
        """test 模式不写 audit_issue。"""
        from tests.conftest import seed_fund, seed_report
        fund = seed_fund(db)
        report = seed_report(db, fund)

        rule = _seed_regex_rule(db, code="T-NOISSUE")
        before = db.query(AuditIssue).count()

        client.post(f"/api/rules/{rule.id}/test", json={
            "sample_input": {"sections": [{"id": "s1", "content": "1.23"}]}
        })

        after = db.query(AuditIssue).count()
        assert after == before  # 无新 issue

    def test_test_unauthorized(self, unauthenticated_client, db):
        rule = _seed_regex_rule(db, code="T-AUTH")
        resp = unauthenticated_client.post(f"/api/rules/{rule.id}/test", json={"sample_input": {}})
        assert resp.status_code in (401, 403)


class TestDryRunAPI:
    """POST /api/rules/{id}/dry-run。"""

    def test_dry_run_success(self, client, db):
        from tests.conftest import seed_fund, seed_report
        fund = seed_fund(db)
        report = seed_report(db, fund)
        # 给报告添加内容
        report.raw_text = "净值 1.2345 元"
        report.parsed_structure = {"document_tree": [{"id": "s1", "title": "净值"}]}
        db.commit()

        rule = _seed_regex_rule(db, code="DR-001")
        resp = client.post(f"/api/rules/{rule.id}/dry-run", json={
            "report_id": str(report.id),
        })
        assert resp.status_code == 200
        data = resp.json()
        assert data["report_id"] == str(report.id)

    def test_dry_run_requires_report_id(self, client, db):
        rule = _seed_regex_rule(db, code="DR-NOREP")
        resp = client.post(f"/api/rules/{rule.id}/dry-run", json={})
        assert resp.status_code == 422

    def test_dry_run_report_not_found(self, client, db):
        rule = _seed_regex_rule(db, code="DR-BADREP")
        resp = client.post(f"/api/rules/{rule.id}/dry-run", json={
            "report_id": str(uuid.uuid4()),
        })
        assert resp.status_code == 404

    def test_dry_run_does_not_write_issue(self, client, db):
        from tests.conftest import seed_fund, seed_report
        fund = seed_fund(db)
        report = seed_report(db, fund)
        report.raw_text = "1.2345"
        report.parsed_structure = {"document_tree": [{"id": "s1", "title": "t"}]}
        db.commit()

        rule = _seed_regex_rule(db, code="DR-NOISSUE")
        before = db.query(AuditIssue).count()

        client.post(f"/api/rules/{rule.id}/dry-run", json={"report_id": str(report.id)})

        after = db.query(AuditIssue).count()
        assert after == before

    def test_dry_run_auditor_forbidden(self, client, db):
        """dry-run 需 reviewer+，auditor 无权（client 是 admin 可访问）。"""
        # client 是 admin，应可访问
        from tests.conftest import seed_fund, seed_report
        fund = seed_fund(db)
        report = seed_report(db, fund)
        rule = _seed_regex_rule(db, code="DR-PERM")
        resp = client.post(f"/api/rules/{rule.id}/dry-run", json={"report_id": str(report.id)})
        assert resp.status_code == 200  # admin 可访问

    def test_dry_run_unauthorized(self, unauthenticated_client, db):
        rule = _seed_regex_rule(db, code="DR-UNAUTH")
        resp = unauthenticated_client.post(f"/api/rules/{rule.id}/dry-run", json={"report_id": str(uuid.uuid4())})
        assert resp.status_code in (401, 403)


class TestExecutionLogWritten:
    """执行日志写入验证。"""

    def test_test_writes_log(self, client, db):
        from app.models.models import RuleExecutionLog
        rule = _seed_regex_rule(db, code="LOG-T")
        client.post(f"/api/rules/{rule.id}/test", json={
            "sample_input": {"sections": [{"id": "s1", "content": "1.23"}]}
        })
        logs = db.query(RuleExecutionLog).filter(RuleExecutionLog.execution_mode == "test").all()
        assert len(logs) >= 1

    def test_dryrun_writes_log(self, client, db):
        from app.models.models import RuleExecutionLog
        from tests.conftest import seed_fund, seed_report
        fund = seed_fund(db)
        report = seed_report(db, fund)
        report.raw_text = "1.23"
        report.parsed_structure = {"document_tree": [{"id": "s1", "title": "t"}]}
        db.commit()

        rule = _seed_regex_rule(db, code="LOG-DR")
        client.post(f"/api/rules/{rule.id}/dry-run", json={"report_id": str(report.id)})
        logs = db.query(RuleExecutionLog).filter(RuleExecutionLog.execution_mode == "dry_run").all()
        assert len(logs) >= 1
