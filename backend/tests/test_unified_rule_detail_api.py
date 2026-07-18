"""统一规则详情端点测试（硬切后仅 classification）。"""
import uuid

from app.models.models import UnifiedRule, ClassificationRule
from scripts.rule_migration.category_seed import seed_categories


class TestUnifiedRuleDetailAPI:
    def test_get_extraction_returns_410(self, client, db):
        seed_categories(db)
        rule = UnifiedRule(
            id=uuid.uuid4(),
            rule_kind="extraction",
            code="DET-EXT-001",
            name="提取规则详情测试",
            source="excel_import",
            engine_type="regex",
        )
        db.add(rule)
        db.commit()

        resp = client.get(f"/api/rules/unified/{rule.id}")
        assert resp.status_code == 410
        detail = resp.json()["detail"]
        assert detail["code"] == "RULE_KIND_MOVED"
        assert "/api/extraction-rules" in detail["alternative_api"]

    def test_get_classification_detail(self, client, db):
        seed_categories(db)
        rule = UnifiedRule(
            id=uuid.uuid4(),
            rule_kind="classification",
            code="DET-CLS-001",
            name="分类规则详情测试",
            source="db",
            engine_type="regex",
        )
        db.add(rule)
        db.commit()

        sub = ClassificationRule(
            rule_id=rule.id,
            classify_target="report_type",
            keywords={"all": ["年度报告", "年报"]},
            output_value="annual",
            priority=10,
            production_enabled=False,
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
        seed_categories(db)
        rule = UnifiedRule(
            id=uuid.uuid4(),
            rule_kind="classification",
            code="DET-CODE-001",
            name="按code查找",
            source="db",
            engine_type="regex",
        )
        db.add(rule)
        db.commit()

        resp = client.get("/api/rules/unified/DET-CODE-001")
        assert resp.status_code == 200
        assert resp.json()["code"] == "DET-CODE-001"

    def test_get_comparison_returns_410(self, client, db):
        rule = UnifiedRule(
            id=uuid.uuid4(),
            rule_kind="comparison",
            code="DET-NO-SUB",
            name="无子表",
            source="db",
            engine_type="dsl",
        )
        db.add(rule)
        db.commit()

        resp = client.get(f"/api/rules/unified/{rule.id}")
        assert resp.status_code == 410
