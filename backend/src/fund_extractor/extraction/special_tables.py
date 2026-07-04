"""3.1 主要会计数据和财务指标 — 双行表头解析 + 矩阵展开

AGENTS.md §2.2: 3.1 表结构为"年度 × 份额"矩阵，
真实 Word 报告表头为两行: R0=期间(2025/2024/2023), R1=份额名(A/C)。
"""

from ..config.extraction_rules import ExtractionRules


class SpecialTables31:
    PERIOD_LABELS = ["本年度", "上年度", "前年度"]
    SHARE_LABELS = ["（份额一）", "（份额二）", "（份额三）", "（份额四）", "（份额五）", "（份额六）"]

    def __init__(self, extraction_rules: ExtractionRules, fund_share_count: int = 2):
        self.extraction_rules = extraction_rules
        self.fund_share_count = fund_share_count

    def parse_two_row_header(
        self, headers: list[list[str]]
    ) -> tuple[list[str], list[str], list[str]]:
        """解析双行表头 → (periods, shares, column_names)

        R0: 期间行（含 3.1.1/3.1.2/3.1.3 段标记）
        R1: 份额名行

        Returns:
            periods: 每列的期间标签
            shares: 每列的份额标签
            column_names: 合并标签（如 "本年度（份额一）"）
        """
        if len(headers) < 2:
            return [], [], []

        r0 = headers[0]
        r1 = headers[1]

        periods = []
        shares = []
        column_names = []

        for data_col_idx, col_idx in enumerate(range(1, min(len(r0), len(r1)))):
            p = r0[col_idx].strip()
            s = r1[col_idx].strip()
            if p and s:
                period_index = data_col_idx // self.fund_share_count
                period = self.PERIOD_LABELS[period_index] if period_index < len(self.PERIOD_LABELS) else p
                share_index = data_col_idx % self.fund_share_count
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
