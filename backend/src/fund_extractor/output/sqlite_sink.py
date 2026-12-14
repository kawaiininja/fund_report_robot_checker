"""SQLiteSink — 持久化输出"""

import sqlite3
import uuid
from datetime import datetime
from pathlib import Path

from ..reconciliation.models import ReconciliationResult


SQLITE_SCHEMA = """
CREATE TABLE IF NOT EXISTS extraction_run (
    run_id TEXT PRIMARY KEY,
    fund_code TEXT NOT NULL,
    report_type TEXT NOT NULL,
    period TEXT,
    source_file TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    tables_found INT DEFAULT 0,
    tables_named INT DEFAULT 0,
    fields_extracted INT DEFAULT 0
);

CREATE TABLE IF NOT EXISTS field_value (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    ufa_address TEXT NOT NULL,
    table_name TEXT NOT NULL,
    sub_table TEXT,
    project TEXT NOT NULL,
    period_label TEXT,
    share_label TEXT,
    column_name TEXT,
    raw_value TEXT,
    numeric_value TEXT,
    source_table_index INT,
    source_row INT,
    source_col INT,
    UNIQUE(run_id, ufa_address)
);

CREATE INDEX IF NOT EXISTS idx_fv_ufa ON field_value(ufa_address);
CREATE INDEX IF NOT EXISTS idx_fv_lookup ON field_value(run_id, ufa_address);
CREATE INDEX IF NOT EXISTS idx_run_fund ON extraction_run(fund_code, report_type, period);

CREATE TABLE IF NOT EXISTS extraction_event (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    level TEXT NOT NULL,
    stage TEXT NOT NULL,
    message TEXT NOT NULL,
    context_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reconciliation_run (
    recon_run_id TEXT PRIMARY KEY,
    extract_run_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    rules_total INT DEFAULT 0,
    rules_passed INT DEFAULT 0,
    rules_failed INT DEFAULT 0,
    rules_skipped INT DEFAULT 0
);

CREATE TABLE IF NOT EXISTS reconciliation_result (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    recon_run_id TEXT NOT NULL,
    rule_sheet TEXT,
    rule_no TEXT,
    formula TEXT NOT NULL,
    status TEXT NOT NULL,
    left_value TEXT,
    right_value TEXT,
    diff_value TEXT,
    missing_fields TEXT,
    message TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_recon_result_run ON reconciliation_result(recon_run_id);
CREATE INDEX IF NOT EXISTS idx_recon_run_extract ON reconciliation_run(extract_run_id);
"""


class SQLiteSink:
    def __init__(self, db_path: Path, batch_size: int = 500):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.batch_size = batch_size
        self._conn: sqlite3.Connection | None = None

    def _connect(self) -> sqlite3.Connection:
        if self._conn is None:
            self._conn = sqlite3.connect(str(self.db_path))
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA foreign_keys=ON")
            self._conn.executescript(SQLITE_SCHEMA)
            self._conn.commit()
        return self._conn

    def ensure_schema(self) -> None:
        self._connect()

    def begin_run(self, meta: dict) -> str:
        conn = self._connect()
        run_id = str(uuid.uuid4())[:8]
        conn.execute(
            """INSERT INTO extraction_run (run_id, fund_code, report_type, period, source_file, started_at, status)
               VALUES (?, ?, ?, ?, ?, ?, 'running')""",
            (
                run_id,
                meta.get("fund_code", ""),
                meta.get("report_type", ""),
                meta.get("period", ""),
                meta.get("source_file", ""),
                datetime.now().isoformat(),
            ),
        )
        conn.commit()
        return run_id

    def write_fields(self, run_id: str, ufa_fields: list) -> None:
        conn = self._connect()
        rows = []
        for f in ufa_fields:
            rows.append((
                run_id, f.ufa, f.table_name,
                getattr(f, "sub_table", None),
                f.item, f.period, getattr(f, "share", None),
                getattr(f, "column_name", None),
                f.raw_value,
                str(f.numeric_value) if f.numeric_value is not None else None,
                f.source_table_index, f.source_row, f.source_col,
            ))

        conn.executemany(
            """INSERT OR IGNORE INTO field_value
               (run_id, ufa_address, table_name, sub_table, project, period_label, share_label,
                column_name, raw_value, numeric_value, source_table_index, source_row, source_col)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows,
        )
        conn.commit()

    def write_event(self, run_id: str, level: str, stage: str, message: str, context: dict | None = None) -> None:
        import json
        conn = self._connect()
        conn.execute(
            "INSERT INTO extraction_event (run_id, level, stage, message, context_json, created_at) VALUES (?, ?, ?, ?, ?, ?)",
            (run_id, level, stage, message, json.dumps(context or {}, ensure_ascii=False), datetime.now().isoformat()),
        )
        conn.commit()

    def finish_run(self, run_id: str, status: str, summary: dict | None = None) -> None:
        conn = self._connect()
        summary = summary or {}
        conn.execute(
            "UPDATE extraction_run SET finished_at=?, status=?, tables_found=?, tables_named=?, fields_extracted=? WHERE run_id=?",
            (
                datetime.now().isoformat(),
                status,
                summary.get("tables_found", 0),
                summary.get("tables_named", 0),
                summary.get("fields_extracted", 0),
                run_id,
            ),
        )
        conn.commit()

    def begin_reconciliation_run(self, extract_run_id: str, scope: str = "current") -> str:
        conn = self._connect()
        recon_run_id = str(uuid.uuid4())[:8]
        conn.execute(
            """INSERT INTO reconciliation_run (recon_run_id, extract_run_id, scope, started_at, status)
               VALUES (?, ?, ?, ?, 'running')""",
            (recon_run_id, extract_run_id, scope, datetime.now().isoformat()),
        )
        conn.commit()
        return recon_run_id

    def write_reconciliation_results(
        self,
        recon_run_id: str,
        results: list[ReconciliationResult],
        rule_meta: list[dict] | None = None,
    ) -> None:
        import json

        conn = self._connect()
        rows = []
        rule_meta = rule_meta or [{} for _ in results]
        for result, meta in zip(results, rule_meta):
            rows.append((
                recon_run_id,
                meta.get("rule_sheet"),
                str(meta.get("rule_no", "")) if meta.get("rule_no") is not None else None,
                result.formula,
                result.status,
                str(result.left_value) if result.left_value is not None else None,
                str(result.right_value) if result.right_value is not None else None,
                str(result.diff_value) if result.diff_value is not None else None,
                json.dumps(result.missing_fields, ensure_ascii=False),
                result.message,
                datetime.now().isoformat(),
            ))
        conn.executemany(
            """INSERT INTO reconciliation_result
               (recon_run_id, rule_sheet, rule_no, formula, status, left_value, right_value,
                diff_value, missing_fields, message, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            rows,
        )
        conn.commit()

    def finish_reconciliation_run(
        self,
        recon_run_id: str,
        status: str,
        summary: dict | None = None,
    ) -> None:
        conn = self._connect()
        summary = summary or {}
        conn.execute(
            """UPDATE reconciliation_run
               SET finished_at=?, status=?, rules_total=?, rules_passed=?,
                   rules_failed=?, rules_skipped=?
               WHERE recon_run_id=?""",
            (
                datetime.now().isoformat(),
                status,
                summary.get("rules_total", 0),
                summary.get("rules_passed", 0),
                summary.get("rules_failed", 0),
                summary.get("rules_skipped", 0),
                recon_run_id,
            ),
        )
        conn.commit()

    def close(self) -> None:
        if self._conn:
            self._conn.close()
            self._conn = None
