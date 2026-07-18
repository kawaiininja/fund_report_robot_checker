"""统一规则治理阶段一 步骤 1.3：统一查询服务 + API 改造测试。

验证目标：
1. list_aggregated_rules 聚合四来源（旧 Rule + RuleConfig + Python + UFA）
2. 按分类树节点 code / rule_kind / source / enabled 过滤
3. get_category_tree 仅返回 classification 一级节点 + 真实计数
4. GET /api/rules/unified 端点返回统一视图
5. GET /api/rule-categories 端点返回动态分类树
6. 旧 GET /api/rules 仍可用（兼容）
"""
import pytest

from app.models.models import Rule, RuleConfig, RuleCategory
from app.services.rule_registry_service import (
    list_aggregated_rules, get_category_tree,
    _aggregate_legacy_rules, _aggregate_rule_configs,
)
from scripts.rule_migration.category_seed import seed_categories


class TestAggregateLegacyRules:
    """旧 Rule 表聚合。"""

    def test_aggregate_legacy(self, db):
        from tests.conftest import seed_rule
        seed_rule(db, code="R-TEST01", name="测试规则1", category="净值校验")
        seed_rule(db, code="R-TEST02", name="测试规则2", category="披露合规")

        rules = _aggregate_legacy_rules(db)
        assert len(rules) == 2
        codes = {r.code for r in rules}
        assert "R-TEST01" in codes
        assert "R-TEST02" in codes

        # 验证映射
        r1 = next(r for r in rules if r.code == "R-TEST01")
        assert r1.source == "db"
        assert r1.engine_type == "regex"
        assert r1.rule_kind == "comparison"  # 净值校验 → comparison
        assert r1.category_code == "数据比对规则.数值容差"

        r2 = next(r for r in rules if r.code == "R-TEST02")
        assert r2.rule_kind == "reconciliation"
        assert r2.category_code == "一致性校验规则.文档内"

    def test_source_fingerprint_stable(self, db):
        from tests.conftest import seed_rule
        seed_rule(db, code="FP-001", name="指纹测试", category="净值校验")
        rules1 = _aggregate_legacy_rules(db)
        rules2 = _aggregate_legacy_rules(db)
        assert rules1[0].source_fingerprint == rules2[0].source_fingerprint


class TestAggregateRuleConfigs:
    """RuleConfig 表聚合。"""

    def test_aggregate_configs(self, db):
        rc = RuleConfig(
            id=__import__("uuid").uuid4(),
            rule_code="DSL-001",
            name="DSL规则",
            rule_type="dsl",
            dsl_expression="x > 0.2",
            enabled=True,
            severity="warning",
        )
        db.add(rc)
        db.commit()

        rules = _aggregate_rule_configs(db)
        assert len(rules) == 1
        r = rules[0]
        assert r.code == "DSL-001"
        assert r.source == "db"
        assert r.engine_type == "dsl"
        assert r.rule_kind == "comparison"





class TestListAggregatedRules:
    """聚合查询过滤。"""

    def test_filter_by_source(self, db):
        from tests.conftest import seed_rule
        seed_rule(db, code="AGG-001", name="旧规则", category="净值校验")

        items, total = list_aggregated_rules(db, source="db")
        assert total >= 1
        assert all(r.source == "db" for r in items)

    def test_filter_by_rule_kind(self, db):
        from tests.conftest import seed_rule
        seed_rule(db, code="KIND-001", name="比对", category="净值校验")

        items, total = list_aggregated_rules(db, rule_kind="comparison")
        assert total >= 1
        assert all(r.rule_kind == "comparison" for r in items)

    def test_filter_by_category_code(self, db):
        from tests.conftest import seed_rule
        seed_rule(db, code="CAT-001", name="净值", category="净值校验")

        items, total = list_aggregated_rules(db, category_code="数据比对规则.数值容差")
        assert total >= 1
        assert all(r.category_code == "数据比对规则.数值容差" for r in items)

    def test_pagination(self, db):
        from tests.conftest import seed_rule
        for i in range(5):
            seed_rule(db, code=f"PAGE-{i:02d}", name=f"分页{i}", category="净值校验")

        page1, total1 = list_aggregated_rules(db, page=1, page_size=3)
        page2, total2 = list_aggregated_rules(db, page=2, page_size=3)
        assert total1 == total2
        assert len(page1) <= 3
        assert len(page2) <= 3


class TestGetCategoryTree:
    """分类树真实计数。"""

    def test_tree_structure(self, db):
        seed_categories(db)
        tree = get_category_tree(db)
        assert tree["total"] >= 0
        codes = [n["code"] for n in tree["nodes"]]
        assert "报告分类规则" in codes
        # 硬切：不再暴露 extraction/reconciliation 一级节点
        assert "字段抽取规则" not in codes
        assert "一致性校验规则" not in codes

    def test_real_counts_classification_only(self, db):
        """分类树只统计 classification unified 行。"""
        import uuid
        from app.models.models import UnifiedRule

        seed_categories(db)
        cat = db.query(RuleCategory).filter(RuleCategory.code == "报告分类规则").first()
        db.add(
            UnifiedRule(
                id=uuid.uuid4(),
                category_id=cat.id if cat else None,
                rule_kind="classification",
                code="CNT-CLS-001",
                name="分类计数",
                severity="warning",
                enabled=True,
                status="active",
                source="manual",
                engine_type="regex",
            )
        )
        db.commit()

        tree = get_category_tree(db)
        cls_node = next(n for n in tree["nodes"] if n["code"] == "报告分类规则")
        assert cls_node["count"] >= 1

    def test_total_equals_classification_count(self, db):
        """total 等于 classification 聚合条数。"""
        seed_categories(db)
        tree = get_category_tree(db)
        assert tree["total"] == sum(n["count"] for n in tree["nodes"])

    def test_icon_preserved(self, db):
        """一级分类 icon 保留。"""
        seed_categories(db)
        tree = get_category_tree(db)
        icons = {n["code"]: n["icon"] for n in tree["nodes"]}
        assert icons["报告分类规则"] == "🏷️"


class TestRuleCategoriesAPI:
    """GET /api/rule-categories 端点。"""

    def test_get_categories_unauthorized(self, unauthenticated_client):
        """未认证应返回 401。"""
        resp = unauthenticated_client.get("/api/rule-categories")
        assert resp.status_code in (401, 403)

    def test_get_categories_authorized(self, client, db):
        """已认证应返回分类树。"""
        seed_categories(db)
        resp = client.get("/api/rule-categories")
        assert resp.status_code == 200
        data = resp.json()
        assert "total" in data
        assert "nodes" in data
        assert any(n["code"] == "报告分类规则" for n in data["nodes"])

    def test_categories_with_real_counts(self, client, db):
        """端点仅返回 classification 节点。"""
        seed_categories(db)
        resp = client.get("/api/rule-categories")
        assert resp.status_code == 200
        data = resp.json()
        codes = {n["code"] for n in data["nodes"]}
        assert "报告分类规则" in codes
        assert "字段抽取规则" not in codes


class TestUnifiedRulesAPI:
    """GET /api/rules/unified 端点。"""

    def test_get_unified_unauthorized(self, unauthenticated_client):
        resp = unauthenticated_client.get("/api/rules/unified")
        assert resp.status_code in (401, 403)

    def test_get_unified_authorized(self, client, db):
        from tests.conftest import seed_rule
        seed_rule(db, code="UNI-API-001", name="统一API测试", category="净值校验")

        resp = client.get("/api/rules/unified")
        assert resp.status_code == 200
        data = resp.json()
        assert "total" in data
        assert "items" in data
        assert data["total"] >= 1
        # 验证统一字段存在
        item = data["items"][0]
        assert "rule_kind" in item
        assert "source" in item
        assert "engine_type" in item

    def test_unified_filter_by_source(self, client, db):
        from tests.conftest import seed_rule
        seed_rule(db, code="SRC-001", name="源过滤", category="净值校验")

        resp = client.get("/api/rules/unified", params={"source": "db"})
        assert resp.status_code == 200
        data = resp.json()
        assert all(item["source"] == "db" for item in data["items"])

    def test_unified_filter_by_kind(self, client, db):
        from tests.conftest import seed_rule
        seed_rule(db, code="KF-001", name="类型过滤", category="净值校验")

        resp = client.get("/api/rules/unified", params={"rule_kind": "comparison"})
        assert resp.status_code == 200
        data = resp.json()
        assert all(item["rule_kind"] == "comparison" for item in data["items"])


class TestLegacyRulesAPICompat:
    """旧 GET /api/rules 仍可用（兼容）。"""

    def test_legacy_list_still_works(self, client, db):
        from tests.conftest import seed_rule
        seed_rule(db, code="COMPAT-001", name="兼容测试", category="净值校验")

        resp = client.get("/api/rules")
        assert resp.status_code == 200
        data = resp.json()
        assert data["total"] >= 1
        assert any(item["code"] == "COMPAT-001" for item in data["items"])
