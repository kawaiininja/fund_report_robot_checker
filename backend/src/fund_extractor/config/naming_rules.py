"""命名规则加载 + 关键词倒排索引 + 去重

从 表格提取规则表.xlsx 加载命名规则（关键词 → 标准表名），
构建倒排索引实现 O(命中关键词数) 的表格识别。
"""

from pathlib import Path
from collections import defaultdict
import re

import pandas as pd

from .models import NamingRule
from ..ufa.mapper import strip_share


# Keep in sync with table_namer.SUB_TABLE_PATTERN
_SUB_TABLE_PATTERN = re.compile(r"-([23])\s*$")


class NamingRules:
    """命名规则引擎"""

    def __init__(self, config_dir: Path):
        self.config_dir = Path(config_dir)
        self.rules: dict[str, list[NamingRule]] = {}  # report_type → rules
        # 倒排索引: keyword → list[rule_index]
        self._index: dict[str, dict[str, list[int]]] = defaultdict(lambda: defaultdict(list))

    def load(self) -> None:
        xlsx_path = self.config_dir / "表格提取规则表.xlsx"
        if not xlsx_path.exists():
            raise FileNotFoundError(f"表格提取规则表.xlsx 未找到: {xlsx_path}")

        xls = pd.ExcelFile(xlsx_path)
        if "表格命名规则（关键词）" in xls.sheet_names:
            try:
                df = pd.read_excel(xlsx_path, sheet_name="表格命名规则（关键词）", dtype=str)
                for report_type in ["年报", "中报", "季报"]:
                    df_filtered = df[df["报告类型"] == report_type]
                    rules = self._parse_naming_sheet(df_filtered, report_type)
                    self.rules[report_type] = rules
                    self._build_index(report_type, rules)
            except Exception as e:
                raise RuntimeError(f"加载命名规则失败 [表格命名规则（关键词）]: {e}") from e
        else:
            sheet_map = {
                "表格命名规则（关键词）-年报": "年报",
                "表格命名规则（关键词）-中报": "中报",
                "表格命名规则（关键词）-季报": "季报",
            }

            for sheet_name, report_type in sheet_map.items():
                try:
                    df = pd.read_excel(xlsx_path, sheet_name=sheet_name, dtype=str)
                    rules = self._parse_naming_sheet(df, report_type)
                    self.rules[report_type] = rules
                    self._build_index(report_type, rules)
                except Exception as e:
                    raise RuntimeError(f"加载命名规则失败 [{sheet_name}]: {e}") from e

    def get_rules(self, report_type: str) -> list[NamingRule]:
        return self.rules.get(report_type, [])

    def get_standard_table_names(self, report_type: str) -> set[str]:
        """Return canonical table names (without share/sub-table suffix) defined for report_type."""
        names: set[str] = set()
        for rule in self.rules.get(report_type, []):
            for name in rule.table_names:
                stripped = _SUB_TABLE_PATTERN.sub("", name)
                stripped = strip_share(stripped)
                if stripped:
                    names.add(stripped)
        return names

    def get_candidates(self, report_type: str, text_blob: str) -> list[tuple[NamingRule, float]]:
        """通过倒排索引快速筛选候选规则，返回 (rule, score)"""
        idx = self._index.get(report_type, {})
        rule_scores: dict[int, int] = defaultdict(int)

        for keyword, rule_indices in idx.items():
            if keyword in text_blob:
                for ri in rule_indices:
                    rule_scores[ri] += 1

        rules = self.rules.get(report_type, [])
        candidates: list[tuple[NamingRule, float]] = []
        for ri, hit_count in rule_scores.items():
            rule = rules[ri]
            score = hit_count / len(rule.keywords)
            candidates.append((rule, score))

        candidates.sort(key=lambda x: x[1], reverse=True)
        return candidates

    # ---- 内部 ----

    def _parse_naming_sheet(self, df: pd.DataFrame, report_type: str) -> list[NamingRule]:
        rules = []
        seen = set()  # 用于 R38–R40 去重

        for _, row in df.iterrows():
            keywords_raw = str(row.get("表格内容关键词", ""))
            if not keywords_raw or keywords_raw == "nan":
                continue

            # 去重 (AGENTS.md R38–R40)
            key = keywords_raw.strip()
            if key in seen:
                continue
            seen.add(key)

            keywords = [k.strip() for k in key.split("&") if k.strip()]
            table_names = []
            for i in range(1, 7):
                col = f"表格名称{i}"
                val = str(row.get(col, "")).strip() if col in df.columns else ""
                if val and val != "nan":
                    table_names.append(val)

            if keywords and table_names:
                rules.append(NamingRule(keywords=keywords, table_names=table_names))

        return rules

    def _build_index(self, report_type: str, rules: list[NamingRule]) -> None:
        idx = self._index[report_type]
        for ri, rule in enumerate(rules):
            for kw in rule.keywords:
                idx[kw].append(ri)
