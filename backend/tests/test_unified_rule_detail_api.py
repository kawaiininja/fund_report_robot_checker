"""统一规则治理阶段二 步骤 2.3：统一规则详情端点测试。

验证目标：
1. GET /api/rules/unified/{id} 返回含子表扩展字段
2. extraction 规则返回 extraction_detail
3. classification 规则返回 classification_detail
4. 不存在的规则返回 404
5. 支持按 code 查找（非 UUID）
"""
import uuid

import pytest

from app.models.models import UnifiedRule, ExtractionRule, ClassificationRule
from scripts.rule_migration.category_seed import seed_categories


class TestUnifiedRuleDetailAPI:
    """统一规则详情端点。"""

    def test_get_extraction_detail(self, client, db):
        seed_categories(db)
        rule = UnifiedRule(
            id=uuid.uuid4(), rule_kind="extraction", code="DET-EXT-001",
            name="提取规则详情测试", source="excel_import", engine_type="regex",
        )
        db.add(rule)
        db.commit()

        sub = ExtractionRule(
            rule_id=rule.id, report_type="年报", table_name="资产负债表",
            total_cols="6", item_col="A", data_start_col="B", item_start_row=3,
            column_names={"columns": ["期末数", "上年度"]},
            split_col="C", split_keyword="上年度",
        )
        db.add(sub)
        db.commit()

        resp = client.get(f"/api/rules/unified/{rule.id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["rule_kind"] == "extraction"
        assert data["extraction_detail"] is not None
        assert data["extraction_detail"]["table_name"] == "资产负债表"
        assert data["extraction_detail"]["report_type"] == "年报"
        assert data["extraction_detail"]["column_names"] == ["期末数", "上年度"]
        assert data["extraction_detail"]["split_col"] == "C"
        assert data["classification_detail"] is None

    def test_get_classification_detail(self, client, db):
        seed_categories(db)
        rule = UnifiedRule(
            id=uuid.uuid4(), rule_kind="classification", code="DET-CLS-001",
            name="分类规则详情测试", source="db", engine_type="regex",
        )
        db.add(rule)
        db.commit()

        sub = ClassificationRule(
            rule_id=rule.id, classify_target="report_type",
            keywords={"all": ["年度报告", "年报"]},
            output_value="annual", priority=10, production_enabled=False,
        )
        db.add(sub)
        db.commit()

        resp = client.get(f"/api/rules/unified/{rule.id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["rule_kind"] == "classification"
        assert data["classification_detail"] is not None
        assert data["classification_detail"]["classify_target"] == "report_type"
        assert data["classification_detail"]["keywords"] == ["年度报告", "年报"]
        assert data["classification_detail"]["output_value"] == "annual"
        assert data["classification_detail"]["production_enabled"] is False
        assert data["extraction_detail"] is None

    def test_get_detail_not_found(self, client, db):
        fake_id = str(uuid.uuid4())
        resp = client.get(f"/api/rules/unified/{fake_id}")
        assert resp.status_code == 404

    def test_get_detail_by_code(self, client, db):
        """支持按 code 查找（非 UUID）。"""
        seed_categories(db)
        rule = UnifiedRule(
            id=uuid.uuid4(), rule_kind="extraction", code="DET-CODE-001",
            name="按code查找", source="db", engine_type="regex",
        )
        db.add(rule)
        db.commit()

        resp = client.get("/api/rules/unified/DET-CODE-001")
        assert resp.status_code == 200
        assert resp.json()["code"] == "DET-CODE-001"

    def test_get_detail_no_subtable(self, client, db):
        """无子表的规则返回 null 子表。"""
        rule = UnifiedRule(
            id=uuid.uuid4(), rule_kind="comparison", code="DET-NO-SUB",
            name="无子表", source="db", engine_type="dsl",
        )
        db.add(rule)
        db.commit()

        resp = client.get(f"/api/rules/unified/{rule.id}")
        assert resp.status_code == 200
        data = resp.json()
        assert data["extraction_detail"] is None
        assert data["classification_detail"] is None

    def test_get_detail_unauthorized(self, unauthenticated_client, db):
        rule = UnifiedRule(
            id=uuid.uuid4(), rule_kind="extraction", code="DET-AUTH",
            name="权限测试", source="db", engine_type="regex",
        )
        db.add(rule)
        db.commit()

        resp = unauthenticated_client.get(f"/api/rules/unified/{rule.id}")
        assert resp.status_code in (401, 403)
