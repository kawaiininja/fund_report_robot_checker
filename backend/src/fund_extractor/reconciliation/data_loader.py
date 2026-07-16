"""SQLite data loader for Phase 6 reconciliation."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from pathlib import Path
import re
import sqlite3

from ..ufa.address import ExtractedField
from ..ufa.store import UFAStore


@dataclass(frozen=True)
class ExtractionRunMeta:
    run_id: str
    fund_code: str
    report_type: str
    period: str
    source_file: str
    status: str


class SQLiteReconciliationDataLoader:
    """Load extracted fields from SQLite into UFAStore for evaluation."""

    def __init__(self, db_path: Path):
        self.db_path = Path(db_path)

    def load_run_meta(self, run_id: str) -> ExtractionRunMeta:
        with self._connect() as conn:
            row = conn.execute(
                """SELECT run_id, fund_code, report_type, period, source_file, status
                   FROM extraction_run WHERE run_id=?""",
                (run_id,),
            ).fetchone()

        if row is None:
            raise KeyError(f"extraction run not found: {run_id}")

        return ExtractionRunMeta(
            run_id=row["run_id"],
            fund_code=row["fund_code"],
            report_type=row["report_type"],
            period=row["period"] or "",
            source_file=row["source_file"],
            status=row["status"],
        )

    def load_store(self, run_id: str, prefix: str | None = None) -> UFAStore:
        """Load one extraction run into UFAStore.

        Args:
            run_id: extraction_run.run_id
            prefix: optional cross-period namespace such as "去年年报_".
        """
        store = UFAStore()
        with self._connect() as conn:
            rows = conn.execute(
                """SELECT ufa_address, table_name, sub_table, project, period_label,
                          share_label, column_name, raw_value, numeric_value,
                          source_table_index, source_row, source_col
                   FROM field_value
                   WHERE run_id=?
                   ORDER BY id""",
                (run_id,),
            ).fetchall()

        from ..cleaning.cleaner import heal_percent_numeric

        normalized_prefix = self._normalize_prefix(prefix)
        for row in rows:
            ufa = f"{normalized_prefix}{row['ufa_address']}"
            numeric = self._to_decimal(row["numeric_value"])
            if numeric is not None:
                numeric = heal_percent_numeric(
                    row["raw_value"],
                    numeric,
                    row["column_name"],
                    ufa,
                    row["project"],
                )
            field = ExtractedField(
                table_name=row["table_name"],
                share=row["share_label"],
                sub_table=row["sub_table"],
                item=row["project"],
                period=row["period_label"] or "",
                column_name=row["column_name"],
                raw_value=row["raw_value"] or "",
                numeric_value=numeric,
                ufa=ufa,
                source_table_index=row["source_table_index"] or 0,
                source_row=row["source_row"] or 0,
                source_col=row["source_col"] or 0,
            )
            store.add(field)

        return store

    def find_latest_run(
        self,
        fund_code: str,
        report_type: str,
        period: str | None = None,
    ) -> ExtractionRunMeta | None:
        query = """SELECT run_id, fund_code, report_type, period, source_file, status
                   FROM extraction_run
                   WHERE fund_code=? AND report_type=?"""
        params: list[str] = [fund_code, report_type]
        if period is not None:
            query += " AND period=?"
            params.append(period)
        query += " ORDER BY finished_at DESC, started_at DESC LIMIT 1"

        with self._connect() as conn:
            row = conn.execute(query, params).fetchone()

        if row is None:
            return None
        return ExtractionRunMeta(
            run_id=row["run_id"],
            fund_code=row["fund_code"],
            report_type=row["report_type"],
            period=row["period"] or "",
            source_file=row["source_file"],
            status=row["status"],
        )

    def load_combined_store(
        self,
        current_run_id: str,
        prefixed_run_ids: dict[str, str],
    ) -> UFAStore:
        """Load current fields plus historical fields under formula prefixes."""
        store = self.load_store(current_run_id)
        for prefix, run_id in prefixed_run_ids.items():
            prefixed_store = self.load_store(run_id, prefix=prefix)
            for field in prefixed_store.fields:
                store.add(field)
        return store

    def resolve_cross_period_runs(
        self,
        current_meta: ExtractionRunMeta,
        prefixes: set[str],
    ) -> dict[str, ExtractionRunMeta]:
        """Find latest historical extraction runs needed by cross-period formulas.

        Periods in existing runs are free-form strings. We use conservative
        candidates around the current year and let missing histories remain
        missing fields during evaluation.
        """
        year = self._extract_year(current_meta.period)
        if year is None:
            return {}

        resolved: dict[str, ExtractionRunMeta] = {}
        for prefix in sorted(prefixes):
            for report_type, period in self._period_candidates(prefix, year):
                meta = self.find_latest_run(
                    fund_code=current_meta.fund_code,
                    report_type=report_type,
                    period=period,
                )
                if meta is not None and meta.run_id != current_meta.run_id:
                    resolved[prefix] = meta
                    break
        return resolved

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    def _normalize_prefix(self, prefix: str | None) -> str:
        if not prefix:
            return ""
        return prefix if prefix.endswith("_") else f"{prefix}_"

    def _to_decimal(self, value: str | None) -> Decimal | None:
        if value is None or value == "":
            return None
        try:
            return Decimal(value)
        except InvalidOperation:
            return None

    def _extract_year(self, period: str) -> int | None:
        match = re.search(r"(20\d{2}|19\d{2})", period or "")
        if not match:
            return None
        return int(match.group(1))

    def _period_candidates(self, prefix: str, year: int) -> list[tuple[str, str]]:
        if prefix == "去年年报":
            return [("年报", str(year - 1))]
        if prefix == "前年年报":
            return [("年报", str(year - 2))]
        if prefix == "中报":
            return [("中报", str(year))]
        if prefix in {"1季度报", "2季度报", "3季度报", "4季度报"}:
            quarter = prefix[0]
            return [
                ("季报", f"{year}Q{quarter}"),
                ("季报", f"{year}-Q{quarter}"),
                ("季报", f"{year}第{quarter}季度"),
                ("季报", str(year)),
            ]
        return []

