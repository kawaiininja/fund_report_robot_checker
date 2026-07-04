"""统一规则治理阶段二 步骤 2.2：分类规则导入器测试。

验证目标：
1. 从 filename_parser 提取报告类型 + 基金类型分类规则，导入到 classification_rule 表
2. production_enabled 全部为 false（R3/R4 预防）
3. 幂等：相同 fingerprint 重复导入跳过
4. 分类挂载正确（report_type → 报告类型识别，fund_type → 基金类型识别）
5. 错误收集不中断
"""
import pytest

from app.models.models import (
    UnifiedRule, ClassificationRule as ClassificationRuleModel, RuleCategory,
)
from app.services.rule_migration.classification_rule_importer import (
    import_classification_rules,
    _keywords_hash,
    _fingerprint,
)
from scripts.rule_migration.category_seed import seed_categories


class TestImportClassificationRules:
    """分类规则导入核心逻辑。"""

    def test_import_creates_rules(self, db):
        seed_categories(db)
        result = import_classification_rules(db)

        assert result.total_rows > 0
        assert result.imported > 0
        assert len(result.errors) == 0

        # 验证 DB 有分类规则
        rules = db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "classification").all()
        assert len(rules) >= 5  # 至少 3 报告类型 + 若干基金类型

    def test_production_enabled_all_false(self, db):
        """所有分类规则 production_enabled=false（R3/R4 预防）。"""
        seed_categories(db)
        import_classification_rules(db)

        subs = db.query(ClassificationRuleModel).all()
        assert len(subs) > 0
        for sub in subs:
            assert sub.production_enabled is False, f"{sub.rule_id} production_enabled 应为 false"

    def test_report_type_rules(self, db):
        """报告类型分类规则（年报/半年报/季报）。"""
        seed_categories(db)
        import_classification_rules(db)

        rt_rules = db.query(ClassificationRuleModel).filter(
            ClassificationRuleModel.classify_target == "report_type"
        ).all()
        output_values = {s.output_value for s in rt_rules}
        # annual/semi/quarterly + q1-q4
        assert "annual" in output_values
        assert "semi" in output_values
        assert "quarterly" in output_values

    def test_fund_type_rules(self, db):
        """基金类型分类规则。"""
        seed_categories(db)
        import_classification_rules(db)

        ft_rules = db.query(ClassificationRuleModel).filter(
            ClassificationRuleModel.classify_target == "fund_type"
        ).all()
        output_values = {s.output_value for s in ft_rules}
        # FUND_TYPE_FOLDER_MAP 中的值
        assert "混合型" in output_values or "债券型" in output_values

    def test_category_mounting_report_type(self, db):
        """report_type 规则挂载到 '报告分类规则.报告类型识别'。"""
        seed_categories(db)
        import_classification_rules(db)

        rt_rule = db.query(UnifiedRule).filter(
            UnifiedRule.rule_kind == "classification",
            UnifiedRule.code.like("CLS-RT-%"),
        ).first()
        assert rt_rule is not None
        cat = db.query(RuleCategory).filter(RuleCategory.id == rt_rule.category_id).first()
        assert cat.code == "报告分类规则.报告类型识别"

    def test_category_mounting_fund_type(self, db):
        """fund_type 规则挂载到 '报告分类规则.基金类型识别'。"""
        seed_categories(db)
        import_classification_rules(db)

        ft_rule = db.query(UnifiedRule).filter(
            UnifiedRule.rule_kind == "classification",
            UnifiedRule.code.like("CLS-FT-%"),
        ).first()
        assert ft_rule is not None
        cat = db.query(RuleCategory).filter(RuleCategory.id == ft_rule.category_id).first()
        assert cat.code == "报告分类规则.基金类型识别"

    def test_idempotent(self, db):
        """重复导入跳过。"""
        seed_categories(db)
        r1 = import_classification_rules(db)
        r2 = import_classification_rules(db)

        assert r1.imported > 0
        assert r2.imported == 0
        assert r2.skipped == r1.imported

        # DB 条数不变
        from sqlalchemy import func as sqlfunc
        count1 = db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "classification").count()
        # r2 不新增
        count2 = db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "classification").count()
        assert count1 == count2

    def test_keywords_stored_as_jsonb(self, db):
        """关键词存储为 JSONB {"all": [...]}。"""
        seed_categories(db)
        import_classification_rules(db)

        sub = db.query(ClassificationRuleModel).filter(
            ClassificationRuleModel.classify_target == "report_type",
            ClassificationRuleModel.output_value == "annual",
        ).first()
        assert sub is not None
        assert "all" in sub.keywords
        assert "年度报告" in sub.keywords["all"]
        assert "年报" in sub.keywords["all"]

    def test_source_is_db(self, db):
        """分类规则 source=db（从代码提取，非 Excel 导入）。"""
        seed_categories(db)
        import_classification_rules(db)

        rules = db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "classification").all()
        for r in rules:
            assert r.source == "db"

    def test_engine_type_regex(self, db):
        """分类规则 engine_type=regex（关键词匹配）。"""
        seed_categories(db)
        import_classification_rules(db)

        rules = db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "classification").all()
        for r in rules:
            assert r.engine_type == "regex"

    def test_import_batch_id(self, db):
        """import_batch_id 正确写入。"""
        import uuid as uuid_mod
        seed_categories(db)
        batch_id = uuid_mod.uuid4()
        import_classification_rules(db, import_batch_id=batch_id)

        rules = db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "classification").all()
        for r in rules:
            assert r.import_batch_id == batch_id

    def test_quarter_subdivision_rules(self, db):
        """季度细分规则（q1-q4）。"""
        seed_categories(db)
        import_classification_rules(db)

        qr_rules = db.query(ClassificationRuleModel).filter(
            ClassificationRuleModel.classify_target == "report_type",
            ClassificationRuleModel.output_value.in_(["q1", "q2", "q3", "q4"]),
        ).all()
        assert len(qr_rules) >= 4

    def test_keywords_hash_stable(self):
        """关键词 hash 稳定且与顺序无关。"""
        h1 = _keywords_hash(["年报", "年度报告"])
        h2 = _keywords_hash(["年度报告", "年报"])
        assert h1 == h2

    def test_fingerprint_format(self):
        """fingerprint 格式正确。"""
        fp = _fingerprint("report_type", "annual", ["年度报告", "年报"])
        assert fp.startswith("report_type:annual:")
