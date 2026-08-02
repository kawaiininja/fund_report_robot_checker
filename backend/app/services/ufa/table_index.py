"""Resolve physical table indices for UFA reconciliation issues."""

from __future__ import annotations

import re
import uuid

from sqlalchemy.orm import Session

from app.models.models import UFAFieldValue


# 自期间前缀：公式 token 常带"一季报_X"等前缀指向当前报告字段，
# 但 ufa_field_value.ufa_address 不含此前缀。需在查找时剥离兜底。
_SELF_PERIOD_PREFIXES = (
    "一季报",
    "二季报",
    "三季报",
    "四季报",
    "1季度报",
    "2季度报",
    "3季度报",
    "4季度报",
    "中报",
)


def _strip_self_period_prefix(token: str) -> str | None:
    """剥掉 token 的自期间前缀，返回剩余部分；不匹配返回 None。"""
    for prefix in _SELF_PERIOD_PREFIXES:
        head = f"{prefix}_"
        if token.startswith(head):
            return token[len(head):]
    return None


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
        stripped = _strip_self_period_prefix(token)
        if stripped and stripped in lookup:
            return lookup[stripped]
    return None
