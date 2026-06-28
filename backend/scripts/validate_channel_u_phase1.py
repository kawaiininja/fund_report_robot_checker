#!/usr/bin/env python3
"""Repeatable Phase 1 validation for UFA Channel U.

Usage (from backend/):
    PYTHONPATH=. python scripts/validate_channel_u_phase1.py

Optional env:
    DATABASE_URL — when set, also checks Alembic head and ufa_* tables.
"""

from __future__ import annotations

import os
import subprocess
import sys


BACKEND_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
UFA_TABLES = (
    "ufa_extraction_run",
    "ufa_field_value",
    "ufa_reconciliation_run",
    "ufa_reconciliation_result",
)


def _run_pytest() -> None:
    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "tests/test_channel_u_service.py",
        "tests/test_docx_html_converter.py",
        "tests/test_audit_pipeline_units.py",
        "-q",
    ]
    print("==> Running focused backend tests")
    subprocess.run(cmd, cwd=BACKEND_ROOT, check=True)


def _run_alembic_checks() -> None:
    database_url = os.environ.get("DATABASE_URL")
    if not database_url:
        print("==> Skipping DB checks (DATABASE_URL not set)")
        return

    env = {**os.environ, "PYTHONPATH": BACKEND_ROOT}
    print("==> Checking Alembic head")
    subprocess.run(
        [sys.executable, "-m", "alembic", "heads"],
        cwd=BACKEND_ROOT,
        env=env,
        check=True,
    )

    print("==> Running alembic upgrade head")
    subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=BACKEND_ROOT,
        env=env,
        check=True,
    )

    try:
        from sqlalchemy import create_engine, inspect
    except ImportError as exc:
        raise SystemExit(f"sqlalchemy required for DB checks: {exc}") from exc

    engine = create_engine(database_url)
    inspector = inspect(engine)
    existing = set(inspector.get_table_names())
    missing = [name for name in UFA_TABLES if name not in existing]
    if missing:
        raise SystemExit(f"Missing UFA tables: {', '.join(missing)}")
    print(f"==> Verified tables: {', '.join(UFA_TABLES)}")


def main() -> None:
    os.chdir(BACKEND_ROOT)
    _run_pytest()
    _run_alembic_checks()
    print("Phase 1 validation passed.")


if __name__ == "__main__":
    main()
