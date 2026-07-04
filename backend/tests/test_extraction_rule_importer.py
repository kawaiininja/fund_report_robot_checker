"""统一规则治理阶段二 步骤 2.1：提取规则导入器测试。

验证目标：
1. 从 UFA ExtractionRules 对象导入到 extraction_rule 表
2. 幂等：相同 fingerprint 重复导入跳过
3. fingerprint 变化时更新已有规则
4. 分类挂载正确（有 split_col → 文本段落，无 → 表格数据）
5. 错误行收集不中断整体导入（R8）
6. import_batch_id 正确写入
"""
import uuid
from types import SimpleNamespace

import pytest

from app.models.models import UnifiedRule, ExtractionRule as ExtractionRuleModel, RuleCategory
from app.services.rule_migration.extraction_rule_importer import (
    import_extraction_rules_from_ufa,
    _fingerprint,
    _column_hash,
)
from scripts.rule_migration.category_seed import seed_categories


def _make_ufa_rule(
    table_name: str = "资产负债表",
    total_cols="6",
    item_col="A",
    data_start_col="B",
    item_start_row=3,
    column_names=None,
    split_col=None,
    split_keyword=None,
):
    """构造模拟 UFA ExtractRule 对象。"""
    return SimpleNamespace(
        table_name=table_name,
        total_cols=total_cols,
        item_col=item_col,
        data_start_col=data_start_col,
        item_start_row=item_start_row,
        column_names=column_names or ["期末数", "上年度"],
        split_col=split_col,
        split_keyword=split_keyword,
    )


def _make_ufa_extraction_rules(rule_map: dict) -> SimpleNamespace:
    """构造模拟 UFA ExtractionRules 对象。"""
    return SimpleNamespace(rule_map=rule_map)


class TestImportExtractionRules:
    """提取规则导入核心逻辑。"""

    def test_import_new_rules(self, db):
        seed_categories(db)
        ufa_rules = _make_ufa_extraction_rules({
            "年报": {
                "资产负债表": _make_ufa_rule(
                    table_name="资产负债表",
                    column_names=["期末数", "上年度"],
                ),
                "利润表": _make_ufa_rule(
                    table_name="利润表",
                    column_names=["本期", "上期"],
                ),
            },
            "季报": {
                "主要财务指标": _make_ufa_rule(
                    table_name="主要财务指标",
                    column_names=["本期数"],
                ),
            },
        })

        result = import_extraction_rules_from_ufa(db, ufa_rules)

        assert result.total_rows == 3
        assert result.imported == 3
        assert result.updated == 0
        assert result.skipped == 0
        assert len(result.errors) == 0
        assert result.import_batch_id is not None

        # 验证 DB
        rules = db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "extraction").all()
        assert len(rules) == 3
        for r in rules:
            assert r.source == "excel_import"
            assert r.engine_type == "regex"
            assert r.status == "draft"
            assert r.import_batch_id == result.import_batch_id
            assert r.source_fingerprint is not None

        # 验证子表
        subs = db.query(ExtractionRuleModel).all()
        assert len(subs) == 3
        bs = next(s for s in subs if s.table_name == "资产负债表")
        assert bs.report_type == "年报"
        assert bs.total_cols == "6"
        assert bs.item_col == "A"
        assert bs.column_names == {"columns": ["期末数", "上年度"]}

    def test_idempotent_skip(self, db):
        """相同 fingerprint 重复导入跳过。"""
        seed_categories(db)
        ufa_rules = _make_ufa_extraction_rules({
            "年报": {"资产负债表": _make_ufa_rule(column_names=["期末数", "上年度"])},
        })

        r1 = import_extraction_rules_from_ufa(db, ufa_rules)
        assert r1.imported == 1

        r2 = import_extraction_rules_from_ufa(db, ufa_rules)
        assert r2.imported == 0
        assert r2.skipped == 1
        assert r2.updated == 0

        # DB 仍只有 1 条
        assert db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "extraction").count() == 1

    def test_update_on_fingerprint_change(self, db):
        """fingerprint 变化时更新已有规则。"""
        seed_categories(db)
        ufa_rules_v1 = _make_ufa_extraction_rules({
            "年报": {"资产负债表": _make_ufa_rule(column_names=["期末数", "上年度"])},
        })
        import_extraction_rules_from_ufa(db, ufa_rules_v1)

        # 修改列名，fingerprint 变化
        ufa_rules_v2 = _make_ufa_extraction_rules({
            "年报": {"资产负债表": _make_ufa_rule(column_names=["期末数", "上期"])}
        })
        result = import_extraction_rules_from_ufa(db, ufa_rules_v2)

        assert result.updated == 1
        assert result.imported == 0
        assert result.skipped == 0

        # 验证更新后的子表
        sub = db.query(ExtractionRuleModel).first()
        assert sub.column_names == {"columns": ["期末数", "上期"]}

    def test_category_mounting_no_split(self, db):
        """无 split_col → 挂载到 '字段抽取规则.表格数据'。"""
        seed_categories(db)
        ufa_rules = _make_ufa_extraction_rules({
            "年报": {"资产负债表": _make_ufa_rule(split_col=None)},
        })
        import_extraction_rules_from_ufa(db, ufa_rules)

        rule = db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "extraction").first()
        cat = db.query(RuleCategory).filter(RuleCategory.id == rule.category_id).first()
        assert cat.code == "字段抽取规则.表格数据"

    def test_category_mounting_with_split(self, db):
        """有 split_col → 挂载到 '字段抽取规则.文本段落'。"""
        seed_categories(db)
        ufa_rules = _make_ufa_extraction_rules({
            "年报": {"附注表": _make_ufa_rule(split_col="C", split_keyword="上年度")},
        })
        import_extraction_rules_from_ufa(db, ufa_rules)

        rule = db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "extraction").first()
        cat = db.query(RuleCategory).filter(RuleCategory.id == rule.category_id).first()
        assert cat.code == "字段抽取规则.文本段落"

    def test_error_collection_does_not_abort(self, db):
        """单行错误不中断整体导入（R8）。"""
        seed_categories(db)
        # 用 report_type 为空触发校验错误
        bad_rule = _make_ufa_rule(table_name="正常表")
        good_rule = _make_ufa_rule(table_name="正常表2")
        ufa_rules = SimpleNamespace(rule_map={
            "": {"错误表": bad_rule},  # report_type 为空触发错误
            "年报": {"正常表": good_rule},
        })

        result = import_extraction_rules_from_ufa(db, ufa_rules)

        assert result.total_rows == 2
        assert result.imported == 1  # 正常表导入成功
        assert len(result.errors) == 1
        assert result.errors[0]["report_type"] == ""

    def test_import_batch_id_written(self, db):
        """import_batch_id 正确写入。"""
        seed_categories(db)
        batch_id = uuid.uuid4()
        ufa_rules = _make_ufa_extraction_rules({
            "年报": {"资产负债表": _make_ufa_rule()},
        })

        result = import_extraction_rules_from_ufa(db, ufa_rules, import_batch_id=batch_id)

        assert result.import_batch_id == batch_id
        rule = db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "extraction").first()
        assert rule.import_batch_id == batch_id

    def test_code_format(self, db):
        """code 格式为 EXT-{report_type}-{table_name}。"""
        seed_categories(db)
        ufa_rules = _make_ufa_extraction_rules({
            "年报": {"资产负债表": _make_ufa_rule()},
        })
        import_extraction_rules_from_ufa(db, ufa_rules)

        rule = db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "extraction").first()
        assert rule.code == "EXT-年报-资产负债表"

    def test_column_hash_stable(self):
        """列名 hash 稳定。"""
        h1 = _column_hash(["期末数", "上年度"])
        h2 = _column_hash(["期末数", "上年度"])
        h3 = _column_hash(["期末数", "上期"])
        assert h1 == h2
        assert h1 != h3

    def test_fingerprint_format(self):
        """fingerprint 格式正确。"""
        fp = _fingerprint("年报", "资产负债表", ["期末数", "上年度"])
        assert fp.startswith("年报:资产负债表:")
        assert len(fp) > 20

    def test_multiple_report_types(self, db):
        """多报告类型导入。"""
        seed_categories(db)
        ufa_rules = _make_ufa_extraction_rules({
            "年报": {"资产负债表": _make_ufa_rule(column_names=["A"])},
            "中报": {"资产负债表": _make_ufa_rule(column_names=["B"])},
            "季报": {"主要财务指标": _make_ufa_rule(column_names=["C"])},
        })

        result = import_extraction_rules_from_ufa(db, ufa_rules)

        assert result.imported == 3
        # 同名表不同报告类型应作为不同规则
        rules = db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "extraction").all()
        codes = {r.code for r in rules}
        assert "EXT-年报-资产负债表" in codes
        assert "EXT-中报-资产负债表" in codes
        assert "EXT-季报-主要财务指标" in codes
