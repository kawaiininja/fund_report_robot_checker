"""勾稽规则影子导入器已废弃。"""
import pytest

from app.services.rule_migration.reconciliation_rule_importer import (
    import_reconciliation_rules_from_excel,
    import_reconciliation_rules_from_ufa,
    DeprecatedShadowImporterError,
)


def test_import_from_excel_raises_deprecated(db):
    with pytest.raises(DeprecatedShadowImporterError):
        import_reconciliation_rules_from_excel(db, "/tmp")


def test_import_from_ufa_raises_deprecated(db):
    with pytest.raises(DeprecatedShadowImporterError):
        import_reconciliation_rules_from_ufa(db)
