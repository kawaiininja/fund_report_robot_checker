"""DEPRECATED — 不再写入 unified extraction_rule 影子表。

请使用 scripts/migrate_to_standalone_tables.py 写入 ext_* 独立表。
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from sqlalchemy.orm import Session


@dataclass
class ImportResult:
    total_rows: int = 0
    imported: int = 0
    updated: int = 0
    skipped: int = 0


class DeprecatedShadowImporterError(RuntimeError):
    """影子子表导入路径已废弃。"""


def import_extraction_rules_from_excel(db: Session, excel_path: Path | str) -> ImportResult:
    raise DeprecatedShadowImporterError(
        "import_extraction_rules_from_excel 已废弃；"
        "请改用 scripts/migrate_to_standalone_tables.py"
    )


def import_extraction_rules_from_ufa(db: Session, *args, **kwargs) -> ImportResult:
    raise DeprecatedShadowImporterError(
        "import_extraction_rules_from_ufa 已废弃；"
        "请改用 scripts/migrate_to_standalone_tables.py"
    )
