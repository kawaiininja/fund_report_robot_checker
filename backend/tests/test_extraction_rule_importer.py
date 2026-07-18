"""提取规则影子导入器已废弃。"""
import pytest

from app.services.rule_migration.extraction_rule_importer import (
    import_extraction_rules_from_excel,
    import_extraction_rules_from_ufa,
    DeprecatedShadowImporterError,
)


def test_import_from_excel_raises_deprecated(db):
    with pytest.raises(DeprecatedShadowImporterError):
        import_extraction_rules_from_excel(db, "/tmp/none.xlsx")


def test_import_from_ufa_raises_deprecated(db):
    with pytest.raises(DeprecatedShadowImporterError):
        import_extraction_rules_from_ufa(db)
