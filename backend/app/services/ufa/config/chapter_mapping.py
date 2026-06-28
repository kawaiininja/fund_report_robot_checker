"""Minimal table-name normalization for fund registry (Phase 2)."""


def normalize_collected_table(name: str, report_type: str) -> str:
    return (name or "").strip()
