"""ExtractPipeline — 完整提取流水线编排"""

from pathlib import Path

from ..adapters.docx_raw import DocxRawAdapter, RawTable
from ..cleaning.cleaner import DataCleaner
from ..config.loader import ConfigLoader
from ..config.models import ReportType
from ..extraction.field_extractor import FieldExtractor
from ..extraction.generic_extractor import GenericNumericExtractor
from ..extraction.paragraph_extractor import ParagraphNumericExtractor
from ..naming.keyword_matcher import KeywordMatcher
from ..naming.table_namer import NamedTable, TableNamer
from ..observability.errors import ErrorCode
from ..observability.logging import get_logger
from ..output.sqlite_sink import SQLiteSink
from ..parser.report_parser import ReportParser
from ..parser.table_detector import TableDetector
from ..ufa.address import ExtractedField
from ..ufa.mapper import extract_share
from ..ufa.store import UFAStore
from ..utils.chapter_mapping import normalize_table_name

log = get_logger(__name__)

_FUND_INFO_KEYWORDS = ("基金基本情况", "基金产品概况")


class ExtractionResult:
    def __init__(self, run_id: str, store: UFAStore, summary: dict):
        self.run_id = run_id
        self.store = store
        self.summary = summary


class ExtractPipeline:
    def __init__(self, rules_dir: Path | None = None, *, config_loader=None):
        if config_loader is not None:
            self.loader = config_loader
            self.rules_dir = None
        else:
            self.rules_dir = Path(rules_dir) if rules_dir else None
            self.loader = ConfigLoader(self.rules_dir)
        self._initialized = False
        self._parsers: dict[str, object] = {}
        self._extractors: dict[str, object] = {}
        self._sinks: dict[str, object] = {}

    def initialize(self) -> None:
        if not self._initialized:
            self.loader.load_all()
            self._initialized = True

    def register_parser(self, name: str, parser) -> None:
        self._parsers[name] = parser

    def register_extractor(self, name: str, extractor) -> None:
        self._extractors[name] = extractor

    def register_sink(self, name: str, sink) -> None:
        self._sinks[name] = sink

    def extract_only(
        self,
        report_path: Path,
        fund_code: str,
        report_type: str,
        period: str = "",
        db_path: Path | None = None,
        extract_all_numeric: bool = True,
    ) -> ExtractionResult:
        if not self._initialized:
            self.initialize()

        registry = self.loader.get_fund_registry()
        naming_rules = self.loader.get_naming_rules(report_type)
        extraction_rules = self.loader.get_extraction_rules()
        report_type_enum = ReportType(report_type)

        # Names already valid for the target report type should not be re-normalized.
        valid_table_names = naming_rules.get_standard_table_names(report_type) | extraction_rules.get_table_names(report_type)
        normalize = lambda name: self._normalize_table_name(name, report_type, valid_table_names)

        if not registry.has_fund(fund_code):
            raise ValueError(f"基金代码不在白名单中: {fund_code}")

        log.info("extraction_start", fund_code=fund_code, report_type=report_type, period=period)

        # ---- 解析 ----
        adapter = self._parsers.get("docx") or DocxRawAdapter()
        detector = TableDetector()
        parser = ReportParser(adapter, detector)
        tables = parser.parse(report_path)
        log.info("tables_loaded", count=len(tables))

        # ---- 第一遍：定位 2.1 表，建立实际份额列表（保证 3.1 提取前 fund_share_count 就绪） ----
        matcher = KeywordMatcher(naming_rules)
        t21_table = self._find_fund_info_table(tables, matcher, report_type)
        actual_shares: list[str] = []
        if t21_table:
            actual_shares = self._bootstrap_actual_shares(
                t21_table,
                matcher=matcher,
                naming_rules=naming_rules,
                extraction_rules=extraction_rules,
                registry=registry,
                fund_code=fund_code,
                report_type=report_type,
                report_type_enum=report_type_enum,
            )
        else:
            log.warning(ErrorCode.E_31_SHARE_UNKNOWN.value, reason="2.1 table not found")

        fund_share_count = max(len(actual_shares), 2)
        extractor = FieldExtractor(
            extraction_rules,
            DataCleaner(),
            fund_share_count=fund_share_count,
            report_type=report_type,
        )
        generic_extractor = GenericNumericExtractor(DataCleaner())

        # ---- 第二遍：主提取循环 ----
        store = UFAStore()
        named_count = 0
        unnamed_count = 0
        scope_skipped_count = 0
        generic_fill_count = 0
        share_table_occurrences: dict[tuple[str, str | None], int] = {}
        fields: list[ExtractedField] = []
        extracted_cells: set[tuple[int, int, int]] = set()
        table_meta: dict[int, tuple[str, str | None, str | None]] = {}
        matched_table_names: list[str] = []  # Track ALL matched table names (including "无" tables)

        for t in tables:
            rule = matcher.match_best(report_type, t.text_blob)
            if not rule:
                unnamed_count += 1
                if extract_all_numeric:
                    table_name = f"未命名表_{t.table_index + 1}"
                    generic_fields = generic_extractor.extract_table(
                        table_name=table_name,
                        grid=t.all_cells,
                        table_index=t.table_index,
                        header_row=t.header_row,
                        skip_cells=extracted_cells,
                    )
                    for gf in generic_fields:
                        extracted_cells.add((gf.source_table_index, gf.source_row, gf.source_col))
                    fields.extend(generic_fields)
                    generic_fill_count += len(generic_fields)
                continue

            namer = TableNamer(naming_rules, actual_shares=actual_shares)
            named_entries = namer.expand(t.table_index, rule)
            scoped_entries = [
                NamedTable(
                    table_index=entry.table_index,
                    rule=entry.rule,
                    standard_name=normalize(entry.standard_name),
                    share=entry.share,
                    sub_table=entry.sub_table,
                )
                for entry in named_entries
            ]
            scoped_entries = self._assign_share_occurrence(
                scoped_entries,
                actual_shares,
                share_table_occurrences,
            )

            for scoped_entry in scoped_entries:
                standard_name = scoped_entry.standard_name
                in_scope = self._is_in_scope(registry, fund_code, report_type_enum, scoped_entry)

                if not in_scope:
                    scope_skipped_count += 1
                    if not extract_all_numeric:
                        continue

                table_meta[t.table_index] = (
                    standard_name,
                    scoped_entry.share,
                    scoped_entry.sub_table,
                )
                if standard_name not in matched_table_names:
                    matched_table_names.append(standard_name)

                if standard_name == "3.1 主要会计数据和财务指标" and not actual_shares:
                    log.warning(
                        ErrorCode.E_31_SHARE_UNKNOWN.value,
                        reason="fund_share_count unknown before 3.1 extraction",
                    )
                    if not extract_all_numeric:
                        continue

                if standard_name == "3.1 主要会计数据和财务指标":
                    extracted = extractor.extract_31(
                        headers=t.headers,
                        data=t.data,
                        table_index=t.table_index,
                        header_offset=t.header_row + 1,
                    )
                else:
                    extracted = extractor.extract(
                        report_type=report_type,
                        table_name=standard_name,
                        share=scoped_entry.share,
                        sub_table=scoped_entry.sub_table,
                        row_range=(0, len(t.data)),
                        col_range=(0, t.cols),
                        grid=t.all_cells,
                        table_index=t.table_index,
                    )
                for ef in extracted:
                    extracted_cells.add((ef.source_table_index, ef.source_row, ef.source_col))
                fields.extend(extracted)

                if standard_name == "2.1 基金基本情况" and not actual_shares:
                    actual_shares = self._infer_actual_shares(extracted)
                    fund_share_count = max(len(actual_shares), 2)
                    extractor = FieldExtractor(
                        extraction_rules,
                        DataCleaner(),
                        fund_share_count=fund_share_count,
                        report_type=report_type,
                    )

                named_count += 1

        if extract_all_numeric:
            for t in tables:
                meta = table_meta.get(t.table_index)
                if meta:
                    table_name, share, sub_table = meta
                else:
                    continue
                generic_fields = generic_extractor.extract_table(
                    table_name=table_name,
                    grid=t.all_cells,
                    table_index=t.table_index,
                    share=share,
                    sub_table=sub_table,
                    header_row=t.header_row,
                    skip_cells=extracted_cells,
                )
                for gf in generic_fields:
                    extracted_cells.add((gf.source_table_index, gf.source_row, gf.source_col))
                fields.extend(generic_fields)
                generic_fill_count += len(generic_fields)

        # ---- 正文数值提取 ----
        paragraph_extractor = ParagraphNumericExtractor(DataCleaner())
        paragraphs = adapter.load_paragraphs(report_path)
        paragraph_fields = paragraph_extractor.extract(paragraphs)
        fields.extend(paragraph_fields)

        # ---- UFA Store ----
        for f in fields:
            store.add(f)

        # ---- 持久化 ----
        run_id = ""
        if db_path:
            sink = self._sinks.get("sqlite") or SQLiteSink(db_path)
            run_id = sink.begin_run({
                "fund_code": fund_code,
                "report_type": report_type,
                "period": period,
                "source_file": str(report_path),
            })
            sink.write_fields(run_id, fields)
            if store.duplicate_count:
                sink.write_event(run_id, "warning", "ufa", "duplicate UFA values ignored", {
                    "duplicate_count": store.duplicate_count,
                    "duplicate_keys": store.duplicate_details(limit=20),
                })
            sink.finish_run(run_id, "success" if unnamed_count == 0 else "partial", {
                "tables_found": len(tables),
                "tables_named": named_count,
                "fields_extracted": len(fields),
            })
            sink.close()

        summary = {
            "tables_found": len(tables),
            "tables_named": named_count,
            "tables_unnamed": unnamed_count,
            "tables_scope_skipped": scope_skipped_count,
            "fields_extracted": len(fields),
            "generic_fill_count": generic_fill_count,
            "store_count": store.count,
            "duplicate_ufa_count": store.duplicate_count,
            "duplicate_ufa_keys": store.duplicate_details(limit=20),
            "actual_shares": actual_shares,
            "matched_table_names": matched_table_names,
            "run_id": run_id,
        }

        log.info("extraction_done", **summary)
        return ExtractionResult(run_id, store, summary)

    def _find_fund_info_table(
        self,
        tables: list[RawTable],
        matcher: KeywordMatcher,
        report_type: str,
    ) -> RawTable | None:
        for table in tables:
            rule = matcher.match_best(report_type, table.text_blob)
            if not rule:
                continue
            if any(
                keyword in name
                for name in rule.table_names
                for keyword in _FUND_INFO_KEYWORDS
            ):
                return table
        return None

    @staticmethod
    def _normalize_table_name(
        name: str,
        report_type: str,
        valid_names: set[str],
    ) -> str:
        """Normalize only when the name is not already a valid target-report-type table name.

        This prevents mid-year names such as "7.3 ..." (already correct) from being
        incorrectly mapped to "6.3 ..." by the annual->mid-year prefix conversion.
        """
        if name in valid_names:
            return name
        return normalize_table_name(name, report_type)

    def _bootstrap_actual_shares(
        self,
        t21_table: RawTable,
        *,
        matcher: KeywordMatcher,
        naming_rules,
        extraction_rules,
        registry,
        fund_code: str,
        report_type: str,
        report_type_enum: ReportType,
    ) -> list[str]:
        rule = matcher.match_best(report_type, t21_table.text_blob)
        if not rule:
            return []

        valid_table_names = naming_rules.get_standard_table_names(report_type) | extraction_rules.get_table_names(report_type)
        normalize = lambda name: self._normalize_table_name(name, report_type, valid_table_names)

        namer = TableNamer(naming_rules, actual_shares=[])
        named_entries = namer.expand(t21_table.table_index, rule)
        scoped_entries = [
            NamedTable(
                table_index=entry.table_index,
                rule=entry.rule,
                standard_name=normalize(entry.standard_name),
                share=entry.share,
                sub_table=entry.sub_table,
            )
            for entry in named_entries
        ]

        fields: list[ExtractedField] = []
        extractor = FieldExtractor(extraction_rules, DataCleaner(), fund_share_count=2, report_type=report_type)
        for entry in scoped_entries:
            if not self._is_in_scope(registry, fund_code, report_type_enum, entry):
                continue
            fields.extend(extractor.extract(
                report_type=report_type,
                table_name=entry.standard_name,
                share=entry.share,
                sub_table=entry.sub_table,
                row_range=(0, len(t21_table.data)),
                col_range=(0, t21_table.cols),
                grid=t21_table.all_cells,
                table_index=t21_table.table_index,
            ))

        return self._infer_actual_shares(fields)

    def _is_in_scope(
        self,
        registry,
        fund_code: str,
        report_type: ReportType,
        entry: NamedTable,
    ) -> bool:
        candidates = {entry.standard_name}
        if entry.share:
            candidates.add(f"{entry.standard_name}{entry.share}")
        if entry.sub_table:
            candidates.update({f"{name}{entry.sub_table}" for name in list(candidates)})
        return any(
            registry.is_in_scope(fund_code, report_type, candidate)
            for candidate in candidates
        )

    def _infer_actual_shares(self, fields: list[ExtractedField]) -> list[str]:
        shares: list[str] = []
        for field in fields:
            candidates = [
                field.share,
                extract_share(field.table_name),
                extract_share(field.item),
                extract_share(field.period),
                extract_share(field.column_name or ""),
            ]
            for candidate in candidates:
                if candidate and candidate not in shares:
                    shares.append(candidate)

        if shares:
            return shares

        share_total_fields = [
            field for field in fields
            if "报告期末基金份额总额" in field.item and field.numeric_value is not None
        ]
        labels = ["（份额一）", "（份额二）", "（份额三）", "（份额四）", "（份额五）", "（份额六）"]
        if len(share_total_fields) > 1:
            return labels[: min(len(share_total_fields), len(labels))]
        return []

    def _assign_share_occurrence(
        self,
        entries: list[NamedTable],
        actual_shares: list[str],
        occurrences: dict[tuple[str, str | None], int],
    ) -> list[NamedTable]:
        """Bind repeated physical share tables to actual shares by occurrence."""
        if not actual_shares:
            return entries

        result: list[NamedTable] = [entry for entry in entries if not entry.share]
        groups: dict[tuple[str, str | None], list[NamedTable]] = {}
        for entry in entries:
            if entry.share:
                groups.setdefault((entry.standard_name, entry.sub_table), []).append(entry)

        for key, group in groups.items():
            if len(group) == 1:
                result.extend(group)
                continue
            occurrence = occurrences.get(key, 0)
            occurrences[key] = occurrence + 1
            if occurrence >= len(actual_shares):
                continue
            target_share = actual_shares[occurrence]
            result.extend(entry for entry in group if entry.share == target_share)

        return result
