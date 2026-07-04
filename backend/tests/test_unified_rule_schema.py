"""统一规则治理阶段一：统一表族模型建表与 CRUD 验证。

验证目标（步骤 1.1 验收标准）：
1. 12 张新表可在 SQLite 测试库自动建表（conftest 的 JSONB→JSON / UUID→CHAR 映射生效）
2. 循环外键（unified_rule.current_version_id ↔ rule_version.rule_id）不导致 create_all 报错
3. 各模型可正常 CRUD
4. audit_issue 新增 unified_rule_id / rule_version_id 字段可写入
5. ruleset_revision 单行表可初始化
"""
import uuid
from datetime import date

import pytest
from sqlalchemy.exc import IntegrityError

from app.models.models import (
    AuditIssue,
    RuleCategory,
    UnifiedRule,
    ClassificationRule,
    ExtractionRule,
    ComparisonRule,
    ReconciliationRule,
    RuleVersion,
    RuleExecutionLog,
    RuleTestCase,
    RuleApproval,
    RulesetRevision,
    RuleWorkerHeartbeat,
)


class TestUnifiedRuleSchemaCreation:
    """验证统一表族建表无异常（conftest 的 Base.metadata.create_all 已在模块加载时执行）。"""

    def test_all_new_tables_exist(self, db):
        """12 张新表均存在于 metadata 且可查询。"""
        from app.core.database import Base
        expected = {
            "rule_category", "unified_rule", "classification_rule",
            "extraction_rule", "comparison_rule", "reconciliation_rule",
            "rule_version", "rule_execution_log", "rule_test_case",
            "rule_approval", "ruleset_revision", "rule_worker_heartbeat",
        }
        actual = set(Base.metadata.tables.keys())
        missing = expected - actual
        assert not missing, f"缺失表: {missing}"

    def test_circular_fk_does_not_crash_create_all(self):
        """循环外键 use_alter=True 应使 create_all 正常完成（已在 conftest 模块加载时验证）。"""
        # 若 conftest 的 Base.metadata.create_all 未报错，说明循环外键处理正确
        # 此用例仅作显式占位，实际验证在模块加载阶段
        assert True


class TestRuleCategoryCRUD:
    """分类树节点 CRUD。"""

    def test_create_category(self, db):
        cat = RuleCategory(
            id=uuid.uuid4(),
            code="一致性校验规则",
            name="一致性校验规则",
            icon="🔗",
            rule_kind="reconciliation",
            sort_order=5,
        )
        db.add(cat)
        db.commit()
        db.refresh(cat)

        assert cat.id is not None
        assert cat.code == "一致性校验规则"
        assert cat.sort_order == 5

    def test_category_unique_code(self, db):
        cat1 = RuleCategory(id=uuid.uuid4(), code="UNIQUE_CAT", name="A")
        db.add(cat1)
        db.commit()

        cat2 = RuleCategory(id=uuid.uuid4(), code="UNIQUE_CAT", name="B")
        db.add(cat2)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()

    def test_category_self_reference(self, db):
        parent = RuleCategory(id=uuid.uuid4(), code="一致性校验规则", name="父", sort_order=1)
        db.add(parent)
        db.commit()
        db.refresh(parent)

        child = RuleCategory(
            id=uuid.uuid4(),
            parent_id=parent.id,
            code="一致性校验规则.跨期",
            name="跨期",
            rule_kind="reconciliation",
            sort_order=2,
        )
        db.add(child)
        db.commit()
        db.refresh(child)

        assert child.parent_id == parent.id


class TestUnifiedRuleCRUD:
    """统一规则主表 CRUD。"""

    def test_create_unified_rule_minimal(self, db):
        rule = UnifiedRule(
            id=uuid.uuid4(),
            rule_kind="reconciliation",
            code="G-003",
            name="净资产勾稽",
            severity="warning",
        )
        db.add(rule)
        db.commit()
        db.refresh(rule)

        assert rule.id is not None
        assert rule.status == "draft"
        assert rule.source == "db"
        assert rule.engine_type == "dsl"
        assert rule.enabled is True

    def test_unified_rule_jsonb_fields(self, db):
        rule = UnifiedRule(
            id=uuid.uuid4(),
            rule_kind="comparison",
            code="CMP-001",
            name="字段映射",
            applicable_fund_types=["股票型", "混合型"],
            applicable_fund_codes=["000001", "000002"],
            applicable_report_types=["年报", "中报"],
        )
        db.add(rule)
        db.commit()
        db.refresh(rule)

        assert rule.applicable_fund_types == ["股票型", "混合型"]
        assert rule.applicable_fund_codes == ["000001", "000002"]

    def test_unified_rule_unique_code(self, db):
        r1 = UnifiedRule(id=uuid.uuid4(), rule_kind="reconciliation", code="DUP-CODE", name="A")
        db.add(r1)
        db.commit()

        r2 = UnifiedRule(id=uuid.uuid4(), rule_kind="extraction", code="DUP-CODE", name="B")
        db.add(r2)
        with pytest.raises(IntegrityError):
            db.commit()
        db.rollback()


class TestSubTypeTables:
    """四类规则子表 1:1 扩展。"""

    def _create_unified_rule(self, db, rule_kind="classification", code="CLS-001"):
        rule = UnifiedRule(
            id=uuid.uuid4(),
            rule_kind=rule_kind,
            code=code,
            name=f"规则_{code}",
        )
        db.add(rule)
        db.commit()
        db.refresh(rule)
        return rule

    def test_classification_rule(self, db):
        rule = self._create_unified_rule(db, "classification", "CLS-001")
        sub = ClassificationRule(
            rule_id=rule.id,
            classify_target="fund_type",
            keywords={"all": ["货币", "现金"]},
            output_value="货币型",
            production_enabled=False,
        )
        db.add(sub)
        db.commit()
        db.refresh(sub)

        assert sub.rule_id == rule.id
        assert sub.production_enabled is False
        assert sub.keywords == {"all": ["货币", "现金"]}

    def test_extraction_rule(self, db):
        rule = self._create_unified_rule(db, "extraction", "EXT-001")
        sub = ExtractionRule(
            rule_id=rule.id,
            report_type="年报",
            table_name="资产负债表",
            total_cols="6",
            item_col="A",
            data_start_col="B",
            item_start_row=3,
            column_names={"B": "期末数", "C": "上年度"},
            split_col="C",
            split_keyword="上年度",
        )
        db.add(sub)
        db.commit()
        db.refresh(sub)

        assert sub.table_name == "资产负债表"
        assert sub.column_names["B"] == "期末数"

    def test_comparison_rule(self, db):
        rule = self._create_unified_rule(db, "comparison", "CMP-001")
        sub = ComparisonRule(
            rule_id=rule.id,
            left_ufa="报表.资产负债表.资产总计.期末",
            right_ufa="报表.资产负债表.负债及所有者权益总计.期末",
            operator="eq",
            tolerance_abs=0.01,
            mapping_direction="report→standard",
        )
        db.add(sub)
        db.commit()
        db.refresh(sub)

        assert sub.operator == "eq"
        assert float(sub.tolerance_abs) == 0.01

    def test_reconciliation_rule(self, db):
        rule = self._create_unified_rule(db, "reconciliation", "RECON-001")
        sub = ReconciliationRule(
            rule_id=rule.id,
            recon_scope="current",
            formula="[资产总计] == [负债合计] + [所有者权益合计]",
            raw_formula="资产总计=负债合计+所有者权益合计",
            rule_sheet="当期勾稽",
            rule_no="G-001",
        )
        db.add(sub)
        db.commit()
        db.refresh(sub)

        assert sub.recon_scope == "current"
        assert sub.rule_no == "G-001"


class TestRuleVersionAndCircularFK:
    """版本快照与循环外键。"""

    def test_create_version_and_link_current(self, db):
        rule = UnifiedRule(
            id=uuid.uuid4(),
            rule_kind="reconciliation",
            code="VER-001",
            name="版本测试",
        )
        db.add(rule)
        db.commit()
        db.refresh(rule)

        version = RuleVersion(
            id=uuid.uuid4(),
            rule_id=rule.id,
            version_no=1,
            snapshot={"code": "VER-001", "formula": "A==B"},
            change_summary="初始版本",
        )
        db.add(version)
        db.commit()
        db.refresh(version)

        # 回填 current_version_id（循环外键写入）
        rule.current_version_id = version.id
        db.commit()
        db.refresh(rule)

        assert rule.current_version_id == version.id
        assert version.rule_id == rule.id
        assert version.version_no == 1


class TestExecutionLogAndTestCase:
    """执行日志与测试用例。"""

    def test_execution_log_minimal(self, db):
        rule_id = uuid.uuid4()
        # 先建 unified_rule 满足潜在 FK（execution_log.rule_id 无 FK 约束，但保持数据一致）
        log = RuleExecutionLog(
            id=uuid.uuid4(),
            rule_id=rule_id,
            execution_mode="test",
            status="pass",
            duration_ms=42,
            request_id="req-001",
        )
        db.add(log)
        db.commit()
        db.refresh(log)

        assert log.status == "pass"
        assert log.duration_ms == 42

    def test_test_case_with_sanitized_input(self, db):
        rule = UnifiedRule(
            id=uuid.uuid4(),
            rule_kind="comparison",
            code="TC-001",
            name="用例测试",
        )
        db.add(rule)
        db.commit()

        tc = RuleTestCase(
            id=uuid.uuid4(),
            rule_id=rule.id,
            name="脱敏用例",
            input_data={"fund_code": "XXXXXX", "amount": 0},
            expected_status="fail",
        )
        db.add(tc)
        db.commit()
        db.refresh(tc)

        assert tc.input_data["fund_code"] == "XXXXXX"


class TestRulesetRevisionSingleton:
    """全局修订号单行表。"""

    def test_init_and_increment(self, db):
        rev = RulesetRevision(id=1, revision=0)
        db.add(rev)
        db.commit()
        db.refresh(rev)

        assert rev.id == 1
        assert rev.revision == 0

        rev.revision = 1
        rev.change_reason = "首次发布"
        db.commit()
        db.refresh(rev)

        assert rev.revision == 1


class TestWorkerHeartbeat:
    """worker 心跳。"""

    def test_upsert_heartbeat(self, db):
        hb = RuleWorkerHeartbeat(
            worker_id="host1-pid123-1700000000",
            loaded_revision=0,
            rules_loaded=False,
            rules_source="db",
        )
        db.add(hb)
        db.commit()
        db.refresh(hb)

        assert hb.worker_id == "host1-pid123-1700000000"
        assert hb.rules_loaded is False

        hb.loaded_revision = 5
        hb.rules_loaded = True
        db.commit()
        db.refresh(hb)

        assert hb.loaded_revision == 5


class TestApprovalRecord:
    """审批记录。"""

    def test_create_approval(self, db):
        from tests.conftest import seed_user
        user = seed_user(db, username="approver", role="rule_admin")

        rule = UnifiedRule(
            id=uuid.uuid4(),
            rule_kind="reconciliation",
            code="APP-001",
            name="审批测试",
        )
        db.add(rule)
        db.commit()

        approval = RuleApproval(
            id=uuid.uuid4(),
            rule_id=rule.id,
            action="publish",
            status="pending",
            requested_by=user.id,
            reason="首次发布",
        )
        db.add(approval)
        db.commit()
        db.refresh(approval)

        assert approval.action == "publish"
        assert approval.status == "pending"
        assert approval.requested_by == user.id


class TestAuditIssueCompatFields:
    """audit_issue 新增 unified_rule_id / rule_version_id 兼容字段。"""

    def test_issue_with_unified_rule_ref(self, db):
        from tests.conftest import seed_fund, seed_report
        fund = seed_fund(db)
        report = seed_report(db, fund)

        rule = UnifiedRule(
            id=uuid.uuid4(),
            rule_kind="reconciliation",
            code="ISSUE-001",
            name="issue 关联测试",
        )
        db.add(rule)
        db.commit()
        db.refresh(rule)

        version = RuleVersion(
            id=uuid.uuid4(),
            rule_id=rule.id,
            version_no=1,
            snapshot={"code": "ISSUE-001"},
        )
        db.add(version)
        db.commit()
        db.refresh(version)

        issue = AuditIssue(
            id=uuid.uuid4(),
            report_id=report.id,
            severity="warning",
            title="统一规则关联 issue",
            unified_rule_id=rule.id,
            rule_version_id=version.id,
        )
        db.add(issue)
        db.commit()
        db.refresh(issue)

        assert issue.unified_rule_id == rule.id
        assert issue.rule_version_id == version.id
        # 旧 rule_id 仍可为空（兼容期）
        assert issue.rule_id is None
