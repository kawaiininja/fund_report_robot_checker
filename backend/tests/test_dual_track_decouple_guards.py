"""Phase 0 护栏：双轨解耦后运行时/统一列表不得再依赖影子子表。

验收标准见 docs/superpowers/specs/2026-07-16-excel-to-db-migration-design.md §5.2.1
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

BACKEND = Path(__file__).resolve().parents[1]
FORBIDDEN_ORM = {"ExtractionRule", "ReconciliationRule", "ComparisonRule"}
FORBIDDEN_TABLES = {"extraction_rule", "reconciliation_rule", "comparison_rule"}


def _source(rel: str) -> str:
    return (BACKEND / rel).read_text(encoding="utf-8")


def _shadow_orm_imports_from_app_models(source: str) -> set[str]:
    """仅检测从 app.models(.models) 导入的影子 ORM（不含 fund_extractor dataclass）。"""
    tree = ast.parse(source)
    leaked: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.ImportFrom):
            continue
        mod = node.module or ""
        if "app.models" not in mod and mod != "models":
            continue
        for alias in node.names:
            if alias.name in FORBIDDEN_ORM:
                leaked.add(alias.name)
    return leaked


@pytest.mark.parametrize(
    "rel",
    [
        "app/services/ufa/db_config_loader.py",
        "app/services/ufa/rules_manager.py",
    ],
)
def test_runtime_loaders_do_not_import_shadow_orm(rel: str):
    """Channel U / DbConfigLoader 不得 import 统一影子子表 ORM。"""
    leaked = _shadow_orm_imports_from_app_models(_source(rel))
    assert not leaked, f"{rel} imports forbidden ORM from app.models: {leaked}"


@pytest.mark.parametrize(
    "rel",
    [
        "app/services/ufa/db_config_loader.py",
        "app/services/ufa/rules_manager.py",
    ],
)
def test_runtime_loaders_do_not_reference_shadow_table_names(rel: str):
    """禁止出现影子表名字面量（避免误伤 ExtractionRules 等类名）。"""
    import re
    src = _source(rel)
    for table in FORBIDDEN_TABLES:
        assert not re.search(rf'["\']{table}["\']', src), (
            f"{rel} still quotes table name {table!r}"
        )
        assert f"__tablename__ = \"{table}\"" not in src
        assert f"__tablename__ = '{table}'" not in src


def test_list_aggregated_rules_default_excludes_extraction_reconciliation(client, db):
    """默认统一列表不得出现 extraction / reconciliation（硬切）。"""
    from app.models.models import UnifiedRule, RuleCategory
    import uuid

    cat = db.query(RuleCategory).filter(RuleCategory.code == "报告分类规则").first()
    # 即使库里仍有影子行，聚合也不应返回
    for kind, code in [
        ("extraction", "SHADOW-EXT-GUARD"),
        ("reconciliation", "SHADOW-RECON-GUARD"),
        ("classification", "CLS-GUARD-OK"),
    ]:
        db.add(
            UnifiedRule(
                id=uuid.uuid4(),
                category_id=cat.id if cat and kind == "classification" else None,
                rule_kind=kind,
                code=code,
                name=code,
                severity="warning",
                enabled=True,
                status="active",
                source="manual",
                engine_type="dsl",
            )
        )
    db.commit()

    resp = client.get("/api/rules/unified", params={"page": 1, "page_size": 100})
    assert resp.status_code == 200, resp.text
    kinds = {item["rule_kind"] for item in resp.json()["items"]}
    assert "extraction" not in kinds
    assert "reconciliation" not in kinds
    assert any(i["code"] == "CLS-GUARD-OK" for i in resp.json()["items"])


def test_write_point_inventory_documents_deprecated_importers():
    """写入点清单：旧 003/005 必须标记 deprecated。"""
    for rel in [
        "scripts/rule_migration/003_import_extraction_rules.py",
        "scripts/rule_migration/005_import_reconciliation_rules.py",
    ]:
        src = _source(rel)
        assert "deprecated" in src.lower() or "DEPRECATED" in src, (
            f"{rel} must be marked deprecated"
        )
