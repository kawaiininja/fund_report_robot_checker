"""DB-backed ConfigLoader — 替代 Excel 版 ConfigLoader。

从 8 张独立规则业务表查询数据，构建与 fund_extractor.config.loader.ConfigLoader
相同的返回类型（FundRegistry / NamingRules / ExtractionRules / ReconciliationRules），
但数据来自 DB 而非 Excel 文件。

对应设计文档：docs/superpowers/specs/2026-07-16-excel-to-db-migration-design.md §4.2
"""

from __future__ import annotations

import logging
from collections import defaultdict
from typing import Optional

from sqlalchemy.orm import Session

logger = logging.getLogger(__name__)


class DbConfigLoader:
    """DB-backed configuration loader — replaces Excel-based ConfigLoader.

    Produces instances compatible with fund_extractor.config.loader.ConfigLoader:
    - FundRegistry (fund_extractor.config.fund_registry)
    - NamingRules (fund_extractor.config.naming_rules)
    - ExtractionRules (fund_extractor.config.extraction_rules)
    - ReconciliationRules (fund_extractor.config.reconciliation_rules)
    """

    def __init__(self, db: Session):
        self._db = db
        self._fund_registry = None
        self._naming_rules = None
        self._extraction_rules = None
        self._reconciliation_rules = None
        self._loaded = False

    def load_all(self) -> None:
        """Load all configuration from DB tables."""
        self._fund_registry = self._load_fund_registry()
        self._naming_rules = self._load_naming_rules()
        self._extraction_rules = self._load_extraction_rules()
        self._reconciliation_rules = self._load_reconciliation_rules()
        self._loaded = True
        logger.info(
            "[DbConfigLoader] Loaded: funds=%d, extraction_tables=%d, recon_sheets=%d",
            self._fund_registry.fund_count,
            sum(len(v) for v in self._extraction_rules.rule_map.values()),
            len(self._reconciliation_rules.rules),
        )

    def get_fund_registry(self):
        self._ensure_loaded()
        return self._fund_registry

    def get_naming_rules(self, report_type=None):
        self._ensure_loaded()
        return self._naming_rules

    def get_extraction_rules(self):
        self._ensure_loaded()
        return self._extraction_rules

    def get_reconciliation_rules(self):
        self._ensure_loaded()
        return self._reconciliation_rules

    def _ensure_loaded(self) -> None:
        if not self._loaded:
            raise RuntimeError("DbConfigLoader not loaded — call load_all() first")

    # ---- 基金信息 ----

    def _load_fund_registry(self):
        from app.models.models import Fund, FundCategoryInfo, FundTableInfo
        from fund_extractor.config.fund_registry import FundRegistry
        from fund_extractor.config.models import FundInfo, ReportType
        from fund_extractor.utils.chapter_mapping import normalize_collected_table

        registry = FundRegistry.__new__(FundRegistry)
        registry.config_dir = None
        registry.funds = {}
        registry.fund_tables = defaultdict(dict)
        registry._normalized_tables = defaultdict(dict)

        # fund 表持有权威成立日期；fund_category_info 无此列。
        # 勾稽引擎的首期/成立前期间豁免依赖该字段（缺失时恒 None，豁免失效）。
        established_by_code = {
            row.code.strip(): row.established_date
            for row in self._db.query(Fund).all()
            if row.code and row.established_date
        }

        for row in self._db.query(FundCategoryInfo).all():
            code = row.fund_code.strip()
            if code:
                established = established_by_code.get(code)
                registry.funds[code] = FundInfo(
                    fund_code=code,
                    fund_name=row.fund_name.strip(),
                    fund_type=row.fund_type,
                    establish_date=(
                        established.isoformat() if established is not None else None
                    ),
                )

        report_type_map = {
            "年报": ReportType.ANNUAL,
            "中报": ReportType.SEMI_ANNUAL,
            "季报": ReportType.QUARTERLY,
        }
        for row in self._db.query(FundTableInfo).all():
            code = row.fund_code.strip()
            rt = report_type_map.get(row.report_type.strip())
            tables_str = row.collected_sheet_names or ""
            if code and rt and tables_str.strip():
                tables = [t.strip() for t in tables_str.split(",") if t.strip()]
                if tables:
                    registry.fund_tables[code][rt] = tables
                    registry._normalized_tables[code][rt] = {
                        normalize_collected_table(t, rt.value) for t in tables
                    }

        return registry

    # ---- 命名规则 ----

    def _load_naming_rules(self):
        from app.models.models import ExtNamingRule
        from fund_extractor.config.naming_rules import NamingRules
        from fund_extractor.config.models import NamingRule

        naming = NamingRules.__new__(NamingRules)
        naming.config_dir = None
        naming.rules = {}
        naming._index = defaultdict(lambda: defaultdict(list))

        all_rows = self._db.query(ExtNamingRule).all()
        by_report_type: dict[str, list[NamingRule]] = defaultdict(list)

        for row in all_rows:
            rt = row.report_type.strip()
            keywords_raw = row.keywords if isinstance(row.keywords, list) else []
            table_names_raw = row.table_names if isinstance(row.table_names, list) else []
            if keywords_raw and table_names_raw:
                by_report_type[rt].append(NamingRule(
                    keywords=keywords_raw,
                    table_names=table_names_raw,
                ))

        for rt, rules in by_report_type.items():
            naming.rules[rt] = rules
            naming._build_index(rt, rules)

        return naming

    # ---- 提取规则 ----

    def _load_extraction_rules(self):
        from app.models.models import ExtElementRule, ExtRule31
        from fund_extractor.config.extraction_rules import ExtractionRules
        from fund_extractor.config.models import ExtractRule, ExtractRule31

        ext = ExtractionRules.__new__(ExtractionRules)
        ext.config_dir = None
        ext.rule_map = {}
        ext.rule_31 = {}

        for row in self._db.query(ExtElementRule).all():
            rt = row.report_type.strip()
            table_name = row.table_name.strip()
            if not rt or not table_name:
                continue

            total_cols_raw = (row.total_cols or "X").strip()
            try:
                total_cols: str | int = int(total_cols_raw)
            except (ValueError, TypeError):
                total_cols = total_cols_raw

            column_names = row.column_names if isinstance(row.column_names, list) else []

            rule = ExtractRule(
                table_name=table_name,
                total_cols=total_cols,
                item_col=(row.item_col or "A").strip(),
                data_start_col=(row.data_start_col or "B").strip(),
                item_start_row=row.item_start_row if row.item_start_row else 1,
                column_names=column_names,
                split_col=row.split_col,
                split_keyword=row.split_keyword,
            )
            # 同一表名可能配多条规则（如单/多份额类别的份额变动表），
            # 保留全部，由 field_extractor 按实际列数选择，避免后者覆盖前者
            # 导致单份额类别表的 row 0 数据被当表头跳过（issue c96025c4）。
            ext.rule_map.setdefault(rt, {}).setdefault(table_name, []).append(rule)

        for row in self._db.query(ExtRule31).all():
            column_names = row.column_names if isinstance(row.column_names, list) else []
            if row.share_count and row.share_count >= 2 and column_names:
                ext.rule_31[row.share_count] = ExtractRule31(
                    share_count=row.share_count,
                    total_cols=len(column_names),
                    column_names=column_names,
                )

        return ext

    # ---- 勾稽规则 ----

    def _load_reconciliation_rules(self):
        from app.models.models import (
            ReconAuditDetail,
            ReconCurrentRule,
            ReconCrossRule,
            ReconAuditReportRule,
            ReconAccountingDataRule,
        )
        from fund_extractor.config.reconciliation_rules import ReconciliationRules
        from fund_extractor.reconciliation.models import ReconciliationRule

        recon = ReconciliationRules.__new__(ReconciliationRules)
        recon.config_dir = None
        recon.rules = {}

        # 与 UI 钩稽公式四子标签对齐
        sheet_models = [
            ("当期勾稽", ReconCurrentRule),
            ("跨期勾稽", ReconCrossRule),
            ("审计报告勾稽", ReconAuditReportRule),
            ("账务数据勾稽", ReconAccountingDataRule),
        ]
        rules_by_sheet: dict[str, list[ReconciliationRule]] = {
            name: [] for name, _ in sheet_models
        }

        def _meta_from_row(row) -> dict:
            return {
                "skip_new_fund": bool(getattr(row, "skip_new_fund", False)),
                "skip_cross": bool(getattr(row, "skip_cross", False)),
                "applicable_fund_codes": getattr(row, "applicable_fund_codes", None) or [],
                "excluded_fund_codes": getattr(row, "excluded_fund_codes", None) or [],
                "applicable_fund_types": getattr(row, "applicable_fund_types", None) or [],
                "excluded_fund_types": getattr(row, "excluded_fund_types", None) or [],
                "applicable_report_types": getattr(row, "applicable_report_types", None) or [],
                "remark": getattr(row, "remark", None) or "",
            }

        def _rule_from_raw(sheet: str, row) -> ReconciliationRule:
            meta = _meta_from_row(row)
            return ReconciliationRule(
                formula=row.formula,
                rule_sheet=sheet,
                rule_no=row.rule_no,
                raw_formula=row.formula,
                skip_new_fund=meta["skip_new_fund"],
                skip_cross=meta["skip_cross"],
                applicable_fund_types=meta["applicable_fund_types"],
                excluded_fund_types=meta["excluded_fund_types"],
                applicable_fund_codes=meta["applicable_fund_codes"],
                excluded_fund_codes=meta["excluded_fund_codes"],
                applicable_report_types=meta["applicable_report_types"],
                remark=meta["remark"],
            )

        # 优先从审计明细加载当期/跨期（标准化公式，权威源）
        audit_rows = self._db.query(ReconAuditDetail).all()
        if audit_rows:
            meta_by_sheet_no: dict[tuple[str, str], dict] = {}
            for sheet_name, model in sheet_models[:2]:
                for meta_row in self._db.query(model).all():
                    meta_by_sheet_no[(sheet_name, meta_row.rule_no)] = _meta_from_row(meta_row)

            for row in audit_rows:
                sheet = row.rule_sheet.strip()
                if sheet not in ("当期勾稽", "跨期勾稽"):
                    continue
                meta = meta_by_sheet_no.get((sheet, row.rule_no), {})
                rule = ReconciliationRule(
                    formula=row.standardized_formula,
                    rule_sheet=sheet,
                    rule_no=row.rule_no,
                    raw_formula=row.raw_formula or row.standardized_formula,
                    problem_type=row.problem_type or "",
                    severity=row.severity or "",
                    skip_new_fund=meta.get("skip_new_fund", False),
                    skip_cross=meta.get("skip_cross", False),
                    applicable_fund_types=row.applicable_fund_types or [],
                    excluded_fund_types=row.excluded_fund_types or [],
                    applicable_fund_codes=meta.get("applicable_fund_codes", []),
                    excluded_fund_codes=meta.get("excluded_fund_codes", []),
                    applicable_report_types=row.applicable_report_types or [],
                    remark=meta.get("remark", "")
                    or (row.applicable_report_types and "; ".join(row.applicable_report_types))
                    or "",
                )
                rules_by_sheet[sheet].append(rule)
        else:
            for sheet_name, model in sheet_models[:2]:
                for row in self._db.query(model).all():
                    rules_by_sheet[sheet_name].append(_rule_from_raw(sheet_name, row))

        # 审计报告 / 账务数据：始终从独立表加载（无 audit_detail 权威源）
        for sheet_name, model in sheet_models[2:]:
            for row in self._db.query(model).all():
                rules_by_sheet[sheet_name].append(_rule_from_raw(sheet_name, row))

        recon.rules = rules_by_sheet
        return recon
