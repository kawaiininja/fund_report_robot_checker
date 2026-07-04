"""Ensure UFA unified rules are migrated and imported from repo docs/."""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def main() -> int:
    from app.core.config import settings

    rules_dir = settings.resolved_ufa_rules_dir()
    if rules_dir is None:
        print("ERROR: 未找到 UFA 规则目录（需含 基金信息表.xlsx）")
        return 1
    excel_path = rules_dir / "表格提取规则表.xlsx"
    print(f"UFA rules dir: {rules_dir}")

    from alembic.config import Config
    from alembic import command

    alembic_cfg = Config(str(BACKEND / "alembic.ini"))
    print("Running alembic upgrade head ...")
    command.upgrade(alembic_cfg, "head")

    from app.core.database import SessionLocal
    from scripts.rule_migration.category_seed import seed_categories
    from scripts.rule_migration.python_rule_migration import migrate_python_rules
    from app.services.rule_migration.extraction_rule_importer import import_extraction_rules_from_excel
    from app.services.rule_migration.classification_rule_importer import import_classification_rules
    from app.services.rule_migration.reconciliation_rule_importer import import_reconciliation_rules_from_excel

    db = SessionLocal()
    try:
        print("Seeding rule categories ...")
        n = seed_categories(db)
        db.commit()
        print(f"  categories: {n} nodes")

        print("Importing extraction rules ...")
        ext = import_extraction_rules_from_excel(db, excel_path)
        db.commit()
        print(f"  extraction: imported={ext.imported} updated={ext.updated} skipped={ext.skipped}")

        print("Importing classification rules ...")
        cls = import_classification_rules(db)
        db.commit()
        print(f"  classification: imported={cls.imported} updated={cls.updated} skipped={cls.skipped}")

        print("Importing reconciliation rules ...")
        recon = import_reconciliation_rules_from_excel(db, rules_dir)
        db.commit()
        print(f"  reconciliation: imported={recon.imported} updated={recon.updated} skipped={recon.skipped}")

        from app.models.models import UnifiedRule
        activated = db.query(UnifiedRule).filter(
            UnifiedRule.rule_kind == "reconciliation",
            UnifiedRule.status == "draft",
        ).update({"status": "active", "enabled": True}, synchronize_session=False)
        if activated:
            db.commit()
            print(f"  reconciliation: activated {activated} draft rules")

        print("Migrating python decorator rules ...")
        try:
            py = migrate_python_rules(db)
            db.commit()
            print(f"  python: imported={py.imported} updated={py.updated} skipped={py.skipped}")
        except Exception as exc:
            db.rollback()
            print(f"  python migration skipped (non-blocking): {exc}")
    finally:
        db.close()

    from app.services.ufa.rules_manager import get_ufa_rules_manager

    snapshot = get_ufa_rules_manager().reload(rules_dir)
    print("Reload UFA snapshot:", snapshot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
