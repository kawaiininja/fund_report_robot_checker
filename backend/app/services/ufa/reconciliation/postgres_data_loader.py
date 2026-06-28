"""PostgreSQL data loader for UFA reconciliation."""

from __future__ import annotations

import re
import uuid
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.models.models import UFAExtractionRun, UFAFieldValue
from app.services.ufa.address import ExtractedField
from app.services.ufa.store import UFAStore


@dataclass(frozen=True)
class ExtractionRunMeta:
    run_id: str
    fund_code: str
    report_type: str
    period: str
    source_file: str
    status: str


class PostgresDataLoader:
    """Load extracted UFA fields from PostgreSQL into UFAStore."""

    def __init__(self, db: Session):
        self.db = db

    def load_run_meta(self, run_id: str) -> ExtractionRunMeta:
        run = self.db.query(UFAExtractionRun).filter(UFAExtractionRun.id == run_id).first()
        if run is None:
            raise KeyError(f"extraction run not found: {run_id}")
        return ExtractionRunMeta(
            run_id=str(run.id),
            fund_code=run.fund_code or "",
            report_type=run.report_type or "",
            period=run.period or "",
            source_file=run.source_file or "",
            status=run.status or "",
        )

    def load_store(self, run_id: str, prefix: str | None = None) -> UFAStore:
        store = UFAStore()
        normalized_prefix = self._normalize_prefix(prefix)
        rows = (
            self.db.query(UFAFieldValue)
            .filter(UFAFieldValue.run_id == run_id)
            .order_by(UFAFieldValue.created_at)
            .all()
        )
        for row in rows:
            field = self._row_to_field(row, normalized_prefix)
            store.add(field)
        return store

    def find_latest_run(
        self,
        fund_code: str,
        report_type: str,
        period: str | None = None,
    ) -> ExtractionRunMeta | None:
        query = (
            self.db.query(UFAExtractionRun)
            .filter(
                UFAExtractionRun.fund_code == fund_code,
                UFAExtractionRun.report_type == report_type,
            )
            .order_by(UFAExtractionRun.created_at.desc())
        )
        if period is not None:
            query = query.filter(UFAExtractionRun.period == period)
        run = query.first()
        if run is None:
            return None
        return self.load_run_meta(str(run.id))

    def load_combined_store(
        self,
        current_run_id: str,
        prefixed_run_ids: dict[str, str],
    ) -> UFAStore:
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

    def _row_to_field(self, row: UFAFieldValue, prefix: str) -> ExtractedField:
        extra = row.extra or {}
        ufa = f"{prefix}{row.ufa_address or extra.get('ufa', '')}"
        return ExtractedField(
            table_name=extra.get("table_name", row.category or ""),
            share=extra.get("share_label") or extra.get("share"),
            sub_table=extra.get("sub_table"),
            item=extra.get("project") or extra.get("item") or row.label or "",
            period=extra.get("period_label") or extra.get("period") or "",
            column_name=extra.get("column_name"),
            raw_value=row.raw_value or "",
            numeric_value=self._to_decimal(row.numeric_value),
            ufa=ufa,
            source_table_index=row.source_table_index or extra.get("source_table_index") or 0,
            source_row=row.source_row or extra.get("source_row") or 0,
            source_col=row.source_col or extra.get("source_col") or 0,
        )

    def _normalize_prefix(self, prefix: str | None) -> str:
        if not prefix:
            return ""
        return prefix if prefix.endswith("_") else f"{prefix}_"

    def _to_decimal(self, value) -> Decimal | None:
        if value is None or value == "":
            return None
        try:
            return Decimal(str(value))
        except (InvalidOperation, ValueError):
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
        if prefix in {"2季度报", "3季度报", "4季度报"}:
            quarter = prefix[0]
            return [
                ("季报", f"{year}Q{quarter}"),
                ("季报", f"{year}-Q{quarter}"),
                ("季报", f"{year}第{quarter}季度"),
                ("季报", str(year)),
            ]
        return []
