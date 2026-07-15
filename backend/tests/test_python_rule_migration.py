"""统一规则治理阶段五：Python 规则元数据迁移测试。"""
import pytest

from app.models.models import UnifiedRule
from scripts.rule_migration.category_seed import seed_categories
from scripts.rule_migration.python_rule_migration import migrate_python_rules

try:
    import app.services.rules.registry
except ModuleNotFoundError:
    pytestmark = pytest.mark.skip(reason="Python rules retired under Strategy A")


class TestMigratePythonRules:
    """Python 规则元数据迁移。"""

    def test_migrate_creates_rules(self, db):
        seed_categories(db)
        result = migrate_python_rules(db)

        assert result.total > 0
        assert result.imported > 0
        assert len(result.errors) == 0

        rules = db.query(UnifiedRule).filter(UnifiedRule.source == "python").all()
        assert len(rules) >= 1
        for r in rules:
            assert r.engine_type == "python_decorator"
            assert r.status == "active"
            assert r.engine_ref.startswith("app.services.rules.registry:")

    def test_idempotent(self, db):
        seed_categories(db)
        r1 = migrate_python_rules(db)
        r2 = migrate_python_rules(db)

        assert r1.imported > 0
        assert r2.imported == 0

    def test_source_is_python(self, db):
        seed_categories(db)
        migrate_python_rules(db)

        rules = db.query(UnifiedRule).filter(UnifiedRule.source == "python").all()
        for r in rules:
            assert r.source == "python"

    def test_engine_ref_format(self, db):
        seed_categories(db)
        migrate_python_rules(db)

        rules = db.query(UnifiedRule).filter(UnifiedRule.source == "python").all()
        for r in rules:
            assert ":" in r.engine_ref
            assert r.engine_ref.startswith("app.services.rules.registry:")
