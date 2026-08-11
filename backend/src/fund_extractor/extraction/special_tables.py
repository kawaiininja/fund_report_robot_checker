"""3.1 主要会计数据和财务指标 — 双行表头解析 + 矩阵展开

AGENTS.md §2.2: 3.1 表结构为"年度 × 份额"矩阵，
真实 Word 报告表头为两行: R0=期间(2025/2024/2023), R1=份额名(A/C)。
"""

from __future__ import annotations

import re

from ..config.extraction_rules import ExtractionRules


class SpecialTables31:
    PERIOD_LABELS_ANNUAL = ["本年度", "上年度", "前年度"]
    PERIOD_LABELS_SEMI = ["本期", "上年度"]
    PERIOD_LABELS_QUARTERLY = ["本期", "上年度"]
    SHARE_LABELS = ["（份额一）", "（份额二）", "（份额三）", "（份额四）", "（份额五）", "（份额六）"]
    _YEAR_RE = re.compile(r"(20\d{2})")

    def __init__(self, extraction_rules: ExtractionRules, fund_share_count: int = 2, report_type: str = "年报"):
        self.extraction_rules = extraction_rules
        self.fund_share_count = fund_share_count
        self.report_type = report_type
        self.period_labels = self._period_labels_for(report_type)

    @classmethod
    def _period_labels_for(cls, report_type: str) -> list[str]:
        if report_type == "中报":
            return cls.PERIOD_LABELS_SEMI
        if report_type == "季报":
            return cls.PERIOD_LABELS_QUARTERLY
        return cls.PERIOD_LABELS_ANNUAL

    def _normalize_period(self, raw_period: str) -> str:
        """Normalize raw header period text to a canonical label for the report type."""
        text = raw_period.strip().replace(" ", "").replace("\n", "")
        if not text:
            return self.period_labels[0]
        # Mid-year / quarterly headers usually contain 本期 or 报告期
        if self.report_type in ("中报", "季报"):
            if "本期" in text or "报告期" in text or "报告期末" in text:
                return "本期"
            if "上年度" in text:
                return "上年度"
            return "本期"
        # Annual: keep hard-coded cycle
        for label in self.period_labels:
            if label in text:
                return label
        return self.period_labels[0]

    @classmethod
    def _period_group_key(cls, raw_period: str) -> str:
        """Collapse year headers so '2024年' and '2024年3月12日…' stay one period group."""
        text = (raw_period or "").strip().replace(" ", "").replace("\n", "")
        if not text:
            return ""
        year = cls._YEAR_RE.search(text)
        if year:
            return year.group(1)
        return text

    def parse_two_row_header(
        self, headers: list[list[str]]
    ) -> tuple[list[str], list[str], list[str]]:
        """解析双行表头 → (periods, shares, column_names)

        R0: 期间行（含 3.1.1/3.1.2/3.1.3 段标记）
        R1: 份额名行

        支持单行表头（单份额类别的中报/季报 3.1 表）：此时无份额名行，
        share 默认「（份额一）」，period 从 R0 期间文字推断。避免「借首行
        数据当表头」吃掉真实数据（issue ebf8a36d）。

        Returns:
            periods: 每列的期间标签
            shares: 每列的份额标签
            column_names: 合并标签（如 "本年度（份额一）"）
        """
        if not headers:
            return [], [], []

        single_row = len(headers) == 1
        r0 = headers[0]
        # 单行表头：R1 视为全空占位，share 由 share_index=0 自然得到「（份额一）」
        r1 = headers[1] if not single_row else [""] * len(r0)
        max_cols = len(r0) if single_row else min(len(r0), len(r1))
        if max_cols <= 1:
            return [], [], []

        # Group by calendar year (not raw header text). New share classes often
        # use headers like "2024年3月12日(基金合同生效日)-2024年12月31日" which
        # must stay in the same 上年度 bucket as plain "2024年".
        period_assignments: list[str] = []
        share_indexes: list[int] = []
        current_group_key: str | None = None
        group_index = -1
        index_in_group = -1
        for col_idx in range(1, max_cols):
            text = (r0[col_idx] or "").strip()
            group_key = self._period_group_key(text)
            if group_key != current_group_key:
                current_group_key = group_key
                group_index += 1
                index_in_group = 0
            else:
                index_in_group += 1
            period_assignments.append(
                self.period_labels[group_index]
                if group_index < len(self.period_labels)
                else self.period_labels[-1]
            )
            share_indexes.append(index_in_group)

        periods = []
        shares = []
        column_names = []

        for data_col_idx, col_idx in enumerate(range(1, max_cols)):
            p = (r0[col_idx] or "").strip()
            s = (r1[col_idx] or "").strip()
            if not p:
                continue
            # 单行表头无份额名行，s 必为空——不跳过，share 由 share_index=0
            # 得到「（份额一）」。双行表头仍要求 s 非空。
            if not single_row and not s:
                continue

            period = period_assignments[data_col_idx]
            share_index = share_indexes[data_col_idx]
            if self.fund_share_count > 0:
                share_index = share_index % self.fund_share_count
            share = self.SHARE_LABELS[share_index] if share_index < len(self.SHARE_LABELS) else s

            periods.append(period)
            shares.append(share)
            column_names.append(f"{period}{share}")

        return periods, shares, column_names

    def get_rule(self) -> dict:
        """获取 3.1 专项规则的列名映射，按行标签分组"""
        rule = self.extraction_rules.get_rule_31(self.fund_share_count)
        if rule:
            return {"share_count": rule.share_count, "column_names": rule.column_names}
        return {"share_count": 2, "column_names": []}

    def extract_segments(self, all_cells: list[list[str | None]]) -> list[tuple[str, int, int]]:
        """识别 3.1 表中的 3.1.1 / 3.1.2 / 3.1.3 段"""
        segments = []
        current_label = ""
        current_start = 0

        for row_idx, row in enumerate(all_cells):
            first_cell = (row[0] or "").strip() if row else ""
            label = None
            if "3.1.1" in first_cell:
                label = "3.1.1 期间数据和指标"
            elif "3.1.2" in first_cell:
                label = "3.1.2 期末数据和指标"
            elif "3.1.3" in first_cell:
                label = "3.1.3 累计期末指标"

            if label:
                if current_label:
                    segments.append((current_label, current_start, row_idx))
                current_label = label
                current_start = row_idx

        if current_label:
            segments.append((current_label, current_start, len(all_cells)))

        return segments
