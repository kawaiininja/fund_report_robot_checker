"""Resolve physical table indices for UFA reconciliation issues."""

from __future__ import annotations

import re
import uuid

from sqlalchemy.orm import Session

from app.models.models import UFAFieldValue


def build_ufa_table_index_lookup(db: Session, extract_run_id: str | uuid.UUID) -> dict[str, int]:
    lookup: dict[str, int] = {}
    rows = (
        db.query(UFAFieldValue)
        .filter(UFAFieldValue.run_id == extract_run_id)
        .all()
    )
    for row in rows:
        if row.ufa_address and row.source_table_index is not None:
            lookup[row.ufa_address] = row.source_table_index
    return lookup


def resolve_table_index(
    formula: str,
    missing_fields: list[str] | None,
    lookup: dict[str, int],
) -> int | None:
    candidates: list[str] = []
    if missing_fields:
        candidates.extend(missing_fields)
    if formula:
        candidates.extend(part.strip() for part in re.split(r"[=+\-*/]", formula) if part.strip())
    for token in candidates:
        if token in lookup:
            return lookup[token]
    return None
