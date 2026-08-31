"""PostgreSQL data loader for UFA reconciliation.

Implements the fund_extractor DataLoader Protocol, reading from UFAFieldValue
and UFAExtractionRun tables in PostgreSQL.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.models.models import Report, UFAExtractionRun, UFAFieldValue
from app.services.ufa.address import ExtractedField
from app.services.ufa.store import UFAStore
from fund_extractor.reconciliation.missing_field_attribution import (
    SearchCorpus,
    SectionText,
)

# Re-export ExtractionRunMeta from fund_extractor for consumers that import from here
from fund_extractor.reconciliation.data_loader import ExtractionRunMeta  # noqa: F401

logger = logging.getLogger(__name__)


class PostgresDataLoader:
    """Load extracted UFA fields from PostgreSQL into UFAStore.

    Implements the fund_extractor DataLoader Protocol.
    """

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
        # 同一 run 内所有行的 created_at 相同（批量同事务写入），仅按它排序是
        # 不稳定的：Postgres 对相同键返回任意物理顺序，而 UFAStore 对重复地址
        # 是 first-wins —— 多重出现地址（如货币资金表活期/定期子块各有
        # 「加：应计利息」行）的胜者会在两次重跑间翻转，造成勾稽结果漂移
        # （007746 年报 K140/当期 108 事故）。补上文档坐标次序作为决胜键，
        # 让胜者恒等于「文档中第一次出现」，与提取时内存 store 的行为一致。
        rows = (
            self.db.query(UFAFieldValue)
            .filter(UFAFieldValue.run_id == run_id)
            .order_by(
                UFAFieldValue.created_at,
                UFAFieldValue.source_table_index.asc().nulls_last(),
                UFAFieldValue.source_row.asc().nulls_last(),
                UFAFieldValue.source_col.asc().nulls_last(),
            )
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

    def load_search_corpus(self, run_id: str) -> SearchCorpus:
        """field_missing 归因检索语料（方案三：结构化章节 + raw_text）。

        sections 取自 report.parsed_structure.sections[] 的 (title, full_text)；
        run/报告缺失返回空 SearchCorpus——归因器对空语料保守保留，不 skip。
        """
        run = self.db.query(UFAExtractionRun).filter(UFAExtractionRun.id == run_id).first()
        if run is None:
            return SearchCorpus()
        report = self.db.query(Report).filter(Report.id == run.report_id).first()
        if report is None:
            return SearchCorpus()
        sections = tuple(
            SectionText(
                title=str(section.get("title") or ""),
                full_text=str(section.get("full_text") or ""),
            )
            for section in (report.parsed_structure or {}).get("sections") or []
            if isinstance(section, dict)
        )
        return SearchCorpus(sections=sections, raw_text=report.raw_text or "")

    def resolve_cross_period_runs(
        self,
        current_meta: ExtractionRunMeta,
        prefixes: set[str],
    ) -> dict[str, ExtractionRunMeta]:
        year = self._extract_year(current_meta.period)
        if year is None:
            return {}

        current_quarter = self._extract_quarter(current_meta.period)
        current_report_type = current_meta.report_type or ""

        resolved: dict[str, ExtractionRunMeta] = {}
        for prefix in sorted(prefixes):
            candidates = self._period_candidates(
                prefix, year,
                current_quarter=current_quarter,
                current_report_type=current_report_type,
            )
            found = False
            for report_type, period in candidates:
                meta = self.find_latest_run(
                    fund_code=current_meta.fund_code,
                    report_type=report_type,
                    period=period,
                )
                if meta is not None and meta.run_id != current_meta.run_id:
                    resolved[prefix] = meta
                    found = True
                    break
            if not found:
                logger.info(
                    "[CrossPeriod] 历史报告未找到，跳过相关勾稽 (fund=%s, period=%s, prefix=%s, candidates=%s)",
                    current_meta.fund_code, current_meta.period, prefix,
                    candidates[:2] if candidates else [],
                )
        return resolved

    def _row_to_field(self, row: UFAFieldValue, prefix: str) -> ExtractedField:
        from fund_extractor.cleaning.cleaner import heal_percent_numeric
        from fund_extractor.reconciliation.formula_semantics import is_code_field_text

        extra = row.extra or {}
        ufa = f"{prefix}{row.ufa_address or extra.get('ufa', '')}"
        item = extra.get("project") or extra.get("item") or row.label or ""
        column_name = extra.get("column_name")
        is_code = (
            extra.get("value_type") == "code"
            or is_code_field_text(item, column_name, ufa, row.label)
        )
        numeric = None if is_code else self._to_decimal(row.numeric_value)
        if numeric is not None:
            numeric = heal_percent_numeric(
                row.raw_value,
                numeric,
                column_name,
                ufa,
                item,
                row.label,
            )
        return ExtractedField(
            table_name=extra.get("table_name", row.category or ""),
            share=extra.get("share_label") or extra.get("share"),
            sub_table=extra.get("sub_table"),
            item=item,
            period=extra.get("period_label") or extra.get("period") or "",
            column_name=column_name,
            raw_value=row.raw_value or "",
            # Never re-Decimalize identifier fields (would strip leading zeros).
            numeric_value=numeric,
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

    def _extract_quarter(self, period: str) -> int | None:
        """Extract quarter number from period string like '2025Q1'."""
        match = re.search(r"Q(\d)", period or "", re.IGNORECASE)
        if not match:
            return None
        return int(match.group(1))

    def _period_candidates(
        self,
        prefix: str,
        year: int,
        current_quarter: int | None = None,
        current_report_type: str = "",
    ) -> list[tuple[str, str]]:
        """Generate (report_type, period) candidates for a cross-period prefix.

        The target year is determined by the current report's quarter and type:
        - Annual reports (年报): all quarterly prefixes use the SAME year
          (annual covers Jan-Dec, all Q1-Q4 reports exist for the same year).
        - Semi-annual reports (中报): Q1-Q2 use same year, Q3-Q4 use previous year
          (中报 covers Jan-Jun; Q3-Q4 haven't been published yet).
        - Quarterly reports (季报): prefix quarters BEFORE current quarter use
          same year; prefix quarters AT OR AFTER current quarter use previous year
          (those quarters haven't happened yet in the current year).
        - 中报 prefix: for 中报 reports, use previous year (cross-period comparison);
          for Q3/Q4/annual reports, use same year (中报 already published);
          for Q1/Q2, use previous year (中报 not yet published).
        """
        if prefix == "去年年报":
            return [("年报", str(year - 1))]
        if prefix == "前年年报":
            return [("年报", str(year - 2))]

        # Determine effective quarter for ordering
        if current_report_type in {"年报", "annual", "yearly"}:
            eff_quarter = 4  # Annual covers full year
        elif current_report_type in {"中报", "semi", "semiannual"}:
            eff_quarter = 2  # Semi-annual covers Jan-Jun
        elif current_quarter is not None:
            eff_quarter = current_quarter
        else:
            eff_quarter = 4  # Default: assume full year coverage

        if prefix == "中报":
            if current_report_type in {"中报", "semi", "semiannual"}:
                target_year = year - 1
            elif eff_quarter >= 3:
                target_year = year
            else:
                target_year = year - 1
            return [("中报", str(target_year))]

        if prefix in {"1季度报", "2季度报", "3季度报", "4季度报"}:
            quarter = int(prefix[0])

            if current_report_type in {"年报", "annual", "yearly"}:
                target_year = year
            elif current_report_type in {"中报", "semi", "semiannual"}:
                target_year = year if quarter <= 2 else year - 1
            elif quarter < eff_quarter:
                target_year = year
            else:
                target_year = year - 1

            return [
                ("季报", f"{target_year}Q{quarter}"),
                ("季报", f"{target_year}-Q{quarter}"),
                ("季报", f"{target_year}第{quarter}季度"),
                ("季报", str(target_year)),
            ]

        return []
