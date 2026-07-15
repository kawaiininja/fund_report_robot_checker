"""统一规则治理阶段三 步骤 3.1：勾稽规则落库 + 版本快照测试。

验证目标：
1. 从 UFA ReconciliationRules 导入到 reconciliation_rule 表 + rule_version 版本快照
2. 当期/跨期分类挂载正确
3. 幂等：相同 fingerprint 重复导入跳过
4. fingerprint 变化时更新 + 生成新版本
5. 适用范围字段写入 UnifiedRule JSONB
6. 版本快照含完整规则数据
7. current_version_id 正确关联
8. 错误收集不中断
"""
import uuid

import pytest

from app.models.models import (
    UnifiedRule, ReconciliationRule as ReconciliationRuleModel, RuleVersion, RuleCategory,
)
from app.services.rule_migration.reconciliation_rule_importer import (
    import_reconciliation_rules_from_ufa,
    _formula_hash, _fingerprint, _scope_to_category_code, _scope_to_recon_scope,
)
from scripts.rule_migration.category_seed import seed_categories
from tests.helpers_ufa import make_ufa_reconciliation_rules, _make_ufa_recon_rule


class TestImportReconciliationRules:
    """勾稽规则导入核心逻辑。"""

    def test_import_new_rules(self, db):
        seed_categories(db)
        ufa_rules = make_ufa_reconciliation_rules()

        result = import_reconciliation_rules_from_ufa(db, ufa_rules)

        assert result.total_rows == 3  # 2 当期 + 1 跨期
        assert result.imported == 3
        assert result.versions_created == 3
        assert len(result.errors) == 0

        # 验证 DB
        rules = db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "reconciliation").all()
        assert len(rules) == 3
        for r in rules:
            assert r.source == "excel_import"
            assert r.engine_type == "ufa_ast"
            assert r.status == "active"
            assert r.current_version_id is not None

    def test_version_snapshot_created(self, db):
        """每条规则有初始版本快照。"""
        seed_categories(db)
        ufa_rules = make_ufa_reconciliation_rules()
        import_reconciliation_rules_from_ufa(db, ufa_rules)

        versions = db.query(RuleVersion).all()
        assert len(versions) == 3
        for v in versions:
            assert v.version_no == 1
            assert v.snapshot is not None
            assert "formula" in v.snapshot
            assert "rule_no" in v.snapshot
            assert "recon_scope" in v.snapshot

    def test_current_version_id_linked(self, db):
        """current_version_id 正确关联到版本。"""
        seed_categories(db)
        ufa_rules = make_ufa_reconciliation_rules()
        import_reconciliation_rules_from_ufa(db, ufa_rules)

        rule = db.query(UnifiedRule).filter(
            UnifiedRule.rule_kind == "reconciliation",
            UnifiedRule.code == "RECON-当期勾稽-G-001",
        ).first()
        assert rule is not None
        assert rule.current_version_id is not None

        version = db.query(RuleVersion).filter(RuleVersion.id == rule.current_version_id).first()
        assert version is not None
        assert version.rule_id == rule.id

    def test_scope_current_mounting(self, db):
        """当期勾稽挂载到 '一致性校验规则.文档内'。"""
        seed_categories(db)
        ufa_rules = make_ufa_reconciliation_rules()
        import_reconciliation_rules_from_ufa(db, ufa_rules)

        rule = db.query(UnifiedRule).filter(
            UnifiedRule.code == "RECON-当期勾稽-G-001",
        ).first()
        cat = db.query(RuleCategory).filter(RuleCategory.id == rule.category_id).first()
        assert cat.code == "一致性校验规则.文档内"

        sub = db.query(ReconciliationRuleModel).filter(
            ReconciliationRuleModel.rule_id == rule.id
        ).first()
        assert sub.recon_scope == "current"

    def test_scope_cross_mounting(self, db):
        """跨期勾稽挂载到 '一致性校验规则.跨期'。"""
        seed_categories(db)
        ufa_rules = make_ufa_reconciliation_rules()
        import_reconciliation_rules_from_ufa(db, ufa_rules)

        rule = db.query(UnifiedRule).filter(
            UnifiedRule.code == "RECON-跨期勾稽-G-042",
        ).first()
        cat = db.query(RuleCategory).filter(RuleCategory.id == rule.category_id).first()
        assert cat.code == "一致性校验规则.跨期"

        sub = db.query(ReconciliationRuleModel).filter(
            ReconciliationRuleModel.rule_id == rule.id
        ).first()
        assert sub.recon_scope == "cross"

    def test_idempotent_skip(self, db):
        """相同 fingerprint 重复导入跳过。"""
        seed_categories(db)
        ufa_rules = make_ufa_reconciliation_rules()

        r1 = import_reconciliation_rules_from_ufa(db, ufa_rules)
        assert r1.imported == 3

        r2 = import_reconciliation_rules_from_ufa(db, ufa_rules)
        assert r2.imported == 0
        assert r2.skipped == 3
        assert r2.versions_created == 0  # 不产生新版本

    def test_update_on_formula_change(self, db):
        """公式变化时更新 + 生成新版本（version_no 递增）。"""
        seed_categories(db)
        ufa_rules = make_ufa_reconciliation_rules()
        import_reconciliation_rules_from_ufa(db, ufa_rules)

        # 修改公式
        modified_rules = type(ufa_rules)(rules={
            "当期勾稽": [_make_ufa_recon_rule(
                formula="[资产总计] != [负债合计] + [所有者权益合计]",  # 改 == 为 !=
                rule_no="G-001",
            )],
            "跨期勾稽": [],
        })
        result = import_reconciliation_rules_from_ufa(db, modified_rules)

        assert result.updated == 1
        assert result.versions_created == 1

        # 验证版本号递增
        rule = db.query(UnifiedRule).filter(
            UnifiedRule.code == "RECON-当期勾稽-G-001",
        ).first()
        versions = db.query(RuleVersion).filter(
            RuleVersion.rule_id == rule.id
        ).order_by(RuleVersion.version_no).all()
        assert len(versions) == 2
        assert versions[0].version_no == 1
        assert versions[1].version_no == 2
        assert rule.current_version_id == versions[1].id

    def test_applicable_fund_types_stored(self, db):
        """适用基金类型写入 UnifiedRule JSONB。"""
        seed_categories(db)
        from types import SimpleNamespace
        ufa_rules = SimpleNamespace(rules={
            "当期勾稽": [_make_ufa_recon_rule(
                rule_no="G-CUSTOM",
                applicable_fund_types=["货币型", "债券型"],
                excluded_fund_types=["QDII"],
                skip_new_fund=True,
            )],
            "跨期勾稽": [],
        })
        import_reconciliation_rules_from_ufa(db, ufa_rules)

        rule = db.query(UnifiedRule).filter(
            UnifiedRule.code == "RECON-当期勾稽-G-CUSTOM",
        ).first()
        assert rule.applicable_fund_types == ["货币型", "债券型"]
        assert rule.excluded_fund_types == ["QDII"]
        assert rule.skip_new_fund is True

    def test_error_collection(self, db):
        """错误行收集不中断。"""
        seed_categories(db)
        from types import SimpleNamespace
        # rule_no 为空触发错误
        bad_rule = _make_ufa_recon_rule(rule_no="", formula="A==B")
        good_rule = _make_ufa_recon_rule(rule_no="G-OK", formula="C==D")
        ufa_rules = SimpleNamespace(rules={
            "当期勾稽": [bad_rule, good_rule],
            "跨期勾稽": [],
        })

        result = import_reconciliation_rules_from_ufa(db, ufa_rules)

        assert result.total_rows == 2
        assert result.imported == 1
        assert len(result.errors) == 1

    def test_subtable_fields(self, db):
        """子表字段完整（formula/raw_formula/problem_type/rule_sheet/rule_no/remark）。"""
        seed_categories(db)
        ufa_rules = make_ufa_reconciliation_rules()
        import_reconciliation_rules_from_ufa(db, ufa_rules)

        sub = db.query(ReconciliationRuleModel).filter(
            ReconciliationRuleModel.rule_no == "G-001"
        ).first()
        assert sub is not None
        assert sub.formula == "[资产总计] == [负债合计] + [所有者权益合计]"
        assert sub.rule_sheet == "当期勾稽"
        assert sub.problem_type == "资产负债表恒等式"
        assert sub.recon_scope == "current"

    def test_code_format(self, db):
        """code 格式为 RECON-{sheet}-{rule_no}。"""
        seed_categories(db)
        ufa_rules = make_ufa_reconciliation_rules()
        import_reconciliation_rules_from_ufa(db, ufa_rules)

        codes = {r.code for r in db.query(UnifiedRule).filter(
            UnifiedRule.rule_kind == "reconciliation"
        ).all()}
        assert "RECON-当期勾稽-G-001" in codes
        assert "RECON-当期勾稽-G-011" in codes
        assert "RECON-跨期勾稽-G-042" in codes

    def test_formula_hash_stable(self):
        assert _formula_hash("A==B") == _formula_hash("A==B")
        assert _formula_hash("A==B") != _formula_hash("A!=B")

    def test_fingerprint_format(self):
        fp = _fingerprint("当期勾稽", "G-001", "A==B")
        assert fp.startswith("当期勾稽:G-001:")

    def test_scope_mapping(self):
        assert _scope_to_category_code("当期勾稽") == "一致性校验规则.文档内"
        assert _scope_to_category_code("跨期勾稽") == "一致性校验规则.跨期"
        assert _scope_to_recon_scope("当期勾稽") == "current"
        assert _scope_to_recon_scope("跨期勾稽") == "cross"

    def test_import_batch_id(self, db):
        """import_batch_id 正确写入。"""
        import uuid as uuid_mod
        seed_categories(db)
        batch_id = uuid_mod.uuid4()
        ufa_rules = make_ufa_reconciliation_rules()
        import_reconciliation_rules_from_ufa(db, ufa_rules, import_batch_id=batch_id)

        rules = db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "reconciliation").all()
        for r in rules:
            assert r.import_batch_id == batch_id

    def test_version_snapshot_completeness(self, db):
        """版本快照含完整规则数据。"""
        seed_categories(db)
        ufa_rules = make_ufa_reconciliation_rules()
        import_reconciliation_rules_from_ufa(db, ufa_rules)

        rule = db.query(UnifiedRule).filter(
            UnifiedRule.code == "RECON-当期勾稽-G-001",
        ).first()
        version = db.query(RuleVersion).filter(
            RuleVersion.id == rule.current_version_id
        ).first()

        snapshot = version.snapshot
        assert snapshot["code"] == "RECON-当期勾稽-G-001"
        assert snapshot["formula"] == "[资产总计] == [负债合计] + [所有者权益合计]"
        assert snapshot["rule_sheet"] == "当期勾稽"
        assert snapshot["rule_no"] == "G-001"
        assert snapshot["recon_scope"] == "current"
        assert snapshot["problem_type"] == "资产负债表恒等式"
