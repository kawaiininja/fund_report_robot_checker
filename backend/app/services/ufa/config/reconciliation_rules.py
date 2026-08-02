"""Load Phase 6 reconciliation rules from Excel workbooks."""

from pathlib import Path
from typing import Any

import pandas as pd

from fund_extractor.reconciliation.models import ReconciliationRule


class ReconciliationRules:
    """Load reconciliation rules from Excel workbooks.

    Production layout (current): ``勾稽规则表.xlsx`` contains sheet ``审计明细``
    with standardized formulas (formerly a separate ``勾稽公式标准化.xlsx``).
    Optional sheets ``当期勾稽`` / ``跨期勾稽`` in the same workbook supply
    filter metadata (不适用新基金, 适用基金类型, …).
    """

    WORKBOOK = "勾稽规则表.xlsx"
    LEGACY_STANDARDIZED_WORKBOOK = "勾稽公式标准化.xlsx"
    AUDIT_SHEET = "审计明细"
    RULE_SHEETS = ("当期勾稽", "跨期勾稽")

    # Column name aliases for the audit-detail sheet (current → legacy fallbacks).
    _SHEET_COL_ALIASES = ("Sheet", "钩稽类型")
    _RAW_FORMULA_ALIASES = ("原公式",)
    _APPLICABLE_TYPES_ALIASES = ("适用基金类型",)
    _EXCLUDED_TYPES_ALIASES = ("不适用基金类型",)
    _APPLICABLE_REPORT_TYPES_ALIASES = ("适用报告类型",)

    def __init__(self, config_dir: Path):
        self.config_dir = Path(config_dir)
        self.rules: dict[str, list[ReconciliationRule]] = {}

    def load(self) -> None:
        raise NotImplementedError(
            "Excel loading removed — use DbConfigLoader from app.services.ufa.db_config_loader"
        )

    def _load_from_excel_deprecated(self) -> None:
        raw_meta = self._load_raw_rules()
        standardized = self._load_standardized_rules(raw_meta)

        if standardized:
            self.rules = standardized
            return

        self.rules = self._raw_meta_to_rules(raw_meta)

    def get_rules(self, scope: str = "all") -> list[ReconciliationRule]:
        if scope == "current":
            return self.rules.get("当期勾稽", [])
        if scope == "cross":
            return self.rules.get("跨期勾稽", [])
        rules: list[ReconciliationRule] = []
        for sheet in self.RULE_SHEETS:
            rules.extend(self.rules.get(sheet, []))
        return rules

    def _load_raw_rules(self) -> dict[tuple[str, str], dict[str, Any]]:
        xlsx_path = self.config_dir / self.WORKBOOK
        if not xlsx_path.exists():
            return {}

        meta: dict[tuple[str, str], dict[str, Any]] = {}
        for sheet in self.RULE_SHEETS:
            try:
                df = pd.read_excel(xlsx_path, sheet_name=sheet, dtype=str)
            except Exception:
                continue
            for idx, row in df.iterrows():
                rule_no = self._clean(row.get("序号")) if "序号" in row.index else ""
                if not rule_no:
                    rule_no = str(idx + 1)
                formula = self._clean(row.get("勾稽公式"))
                if not formula:
                    continue
                meta[(sheet, rule_no)] = {
                    "rule_sheet": sheet,
                    "rule_no": rule_no,
                    "raw_formula": formula,
                    "skip_new_fund": self._is_yes(row.get("不适用新基金") if "不适用新基金" in row.index else row.get("排除新基金")),
                    "skip_cross": self._is_yes(row.get("不适用跨期")),
                    "applicable_fund_types": self._split_list(row.get("适用基金类型")),
                    "excluded_fund_types": self._split_list(row.get("不适用基金类型") if "不适用基金类型" in row.index else row.get("排除基金类型")),
                    "applicable_fund_codes": self._split_list(row.get("适用基金代码")),
                    "excluded_fund_codes": self._split_list(row.get("不适用基金代码") if "不适用基金代码" in row.index else row.get("排除基金代码")),
                    "remark": self._clean(row.get("备注")) if "备注" in row.index else "",
                }
        return meta

    def _standardized_workbook_candidates(self) -> list[Path]:
        """Workbooks that may contain ``审计明细`` (primary first)."""
        candidates: list[Path] = []
        primary = self.config_dir / self.WORKBOOK
        legacy = self.config_dir / self.LEGACY_STANDARDIZED_WORKBOOK
        if primary.exists():
            candidates.append(primary)
        if legacy.exists() and legacy not in candidates:
            candidates.append(legacy)
        return candidates

    def _load_standardized_rules(
        self,
        raw_meta: dict[tuple[str, str], dict[str, Any]],
    ) -> dict[str, list[ReconciliationRule]]:
        for xlsx_path in self._standardized_workbook_candidates():
            try:
                df = pd.read_excel(xlsx_path, sheet_name=self.AUDIT_SHEET, dtype=str)
            except Exception:
                continue

            rules: dict[str, list[ReconciliationRule]] = {sheet: [] for sheet in self.RULE_SHEETS}
            for _, row in df.iterrows():
                sheet = self._resolve_column(row, self._SHEET_COL_ALIASES)
                rule_no = self._clean(row.get("序号"))
                if sheet not in self.RULE_SHEETS or not rule_no:
                    continue

                raw_formula = self._resolve_column(row, self._RAW_FORMULA_ALIASES)
                formula = self._clean(row.get("标准化公式")) or raw_formula
                if not formula:
                    continue

                # 跳过无等号的无效公式（勾稽公式必须含 = 号）
                if "=" not in formula:
                    continue

                meta = raw_meta.get((sheet, rule_no), {})
                # Merge metadata: legacy raw_meta first, then audit-row columns.
                applicable_types = (
                    meta.get("applicable_fund_types")
                    or self._split_list(self._resolve_column(row, self._APPLICABLE_TYPES_ALIASES))
                )
                excluded_types = (
                    meta.get("excluded_fund_types")
                    or self._split_list(self._resolve_column(row, self._EXCLUDED_TYPES_ALIASES))
                )
                applicable_report_types = self._split_list(
                    self._resolve_column(row, self._APPLICABLE_REPORT_TYPES_ALIASES)
                )
                rules.setdefault(sheet, []).append(ReconciliationRule(
                    formula=formula,
                    rule_sheet=sheet,
                    rule_no=rule_no,
                    raw_formula=raw_formula or meta.get("raw_formula", ""),
                    problem_type=self._clean(row.get("问题类型")),
                    severity=self._clean(row.get("严重级别")),
                    skip_new_fund=bool(meta.get("skip_new_fund", False)),
                    skip_cross=bool(meta.get("skip_cross", False)),
                    applicable_fund_types=list(applicable_types),
                    excluded_fund_types=list(excluded_types),
                    applicable_fund_codes=list(meta.get("applicable_fund_codes", [])),
                    excluded_fund_codes=list(meta.get("excluded_fund_codes", [])),
                    applicable_report_types=list(
                        applicable_report_types or meta.get("applicable_report_types", [])
                    ),
                    remark=str(meta.get("remark", "")) or "; ".join(applicable_report_types),
                ))

            if any(rules[sheet] for sheet in self.RULE_SHEETS):
                return rules

        return {}

    def _raw_meta_to_rules(
        self,
        raw_meta: dict[tuple[str, str], dict[str, Any]],
    ) -> dict[str, list[ReconciliationRule]]:
        rules: dict[str, list[ReconciliationRule]] = {sheet: [] for sheet in self.RULE_SHEETS}
        for (sheet, rule_no), meta in raw_meta.items():
            raw_formula = str(meta["raw_formula"])
            rules.setdefault(sheet, []).append(ReconciliationRule(
                formula=raw_formula,
                rule_sheet=sheet,
                rule_no=rule_no,
                raw_formula=raw_formula,
                skip_new_fund=bool(meta.get("skip_new_fund", False)),
                skip_cross=bool(meta.get("skip_cross", False)),
                applicable_fund_types=list(meta.get("applicable_fund_types", [])),
                excluded_fund_types=list(meta.get("excluded_fund_types", [])),
                applicable_fund_codes=list(meta.get("applicable_fund_codes", [])),
                excluded_fund_codes=list(meta.get("excluded_fund_codes", [])),
                remark=str(meta.get("remark", "")),
            ))
        return rules

    def _clean(self, value: Any) -> str:
        text = "" if value is None else str(value).strip()
        return "" if text == "nan" else text

    def _resolve_column(self, row: Any, aliases: tuple[str, ...]) -> str:
        """Return the first non-empty value among column aliases.

        Supports both legacy and current Excel column layouts.
        """
        for alias in aliases:
            value = self._clean(row.get(alias))
            if value:
                return value
        return ""

    def _is_yes(self, value: Any) -> bool:
        return self._clean(value) == "是"

    def _split_list(self, value: Any) -> list[str]:
        text = self._clean(value)
        if not text:
            return []
        normalized = text.replace("，", ",").replace("、", ",").replace(";", ",").replace("；", ",")
        return [part.strip() for part in normalized.split(",") if part.strip()]
