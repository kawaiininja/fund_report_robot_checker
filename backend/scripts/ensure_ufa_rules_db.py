"""Ensure classification unified rules + standalone extraction/recon tables are loaded.

硬切后：
- classification → unified_rule + classification_rule（004）
- extraction / reconciliation → 独立业务表（migrate_to_standalone_tables）
- 不再调用 003/005 灌影子子表
"""

from __future__ import annotations

import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))


def main() -> int:
    from alembic.config import Config
    from alembic import command

    alembic_cfg = Config(str(BACKEND / "alembic.ini"))
    print("Running alembic upgrade head ...")
    command.upgrade(alembic_cfg, "head")

    from app.core.database import SessionLocal
    from scripts.rule_migration.category_seed import seed_categories
    from scripts.rule_migration.python_rule_migration import migrate_python_rules
    from app.services.rule_migration.classification_rule_importer import import_classification_rules

    db = SessionLocal()
    try:
        print("Seeding rule categories ...")
        n = seed_categories(db)
        db.commit()
        print(f"  categories: {n} nodes")

        print("Importing classification rules ...")
        cls = import_classification_rules(db)
        db.commit()
        print(f"  classification: imported={cls.imported} updated={cls.updated} skipped={cls.skipped}")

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

    print("Importing standalone fund/extraction/recon tables ...")
    from scripts.migrate_to_standalone_tables import main as migrate_standalone

    # migrate script uses argparse; invoke as function with no --verify
    old_argv = sys.argv
    try:
        sys.argv = ["migrate_to_standalone_tables.py"]
        migrate_standalone()
    finally:
        sys.argv = old_argv

    from app.services.ufa.rules_manager import get_ufa_rules_manager

    snapshot = get_ufa_rules_manager().reload()
    print("Reload UFA snapshot:", snapshot)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
