"""Report file discovery — fund code / period / report type from paths and filenames."""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from ..config.fund_registry import FundRegistry

CODE_PREFIX_PATTERN = re.compile(r"《(\d{6})_")
LEGAL_NAME_PATTERN = re.compile(r"《(\d{6})_(.+?)(202\d年)")
YEAR_PATTERN = re.compile(r"(\d{4})年")
QUARTER_IN_NAME_PATTERN = re.compile(r"第([1-4])季度")
QUARTER_IN_DIR_PATTERN = re.compile(r"([1-4])季报")


def normalize_report_text(text: str) -> str:
    """Normalize fund/report text for stable substring matching."""
    return (
        text.replace("（", "(")
        .replace("）", ")")
        .replace(" ", "")
        .strip()
    )


def infer_report_type(file_path: Path, report_dir: Path) -> str:
    """Infer 年报/中报/季报 from directory path and filename."""
    name = file_path.name
    if "中期报告" in name or "中期" in name and "报告" in name:
        return "中报"
    if "年度报告" in name or "年报" in name:
        return "年报"
    if "季度报告" in name or re.search(r"第[1-4]季度", name):
        return "季报"

    p = file_path.parent
    while p != report_dir.parent and p != p.parent:
        if "年报" in p.name:
            return "年报"
        if "中报" in p.name:
            return "中报"
        if "季报" in p.name:
            return "季报"
        p = p.parent
    return "年报"


def infer_period(file_path: Path, report_dir: Path) -> str:
    """Infer report period: year for 年报/中报, year+quarter for 季报 (e.g. 2025Q2)."""
    year_match = YEAR_PATTERN.search(file_path.name)
    if not year_match:
        return ""
    year = year_match.group(1)

    quarter_match = QUARTER_IN_NAME_PATTERN.search(file_path.name)
    if quarter_match:
        return f"{year}Q{quarter_match.group(1)}"

    parent = file_path.parent
    while parent != report_dir.parent and parent != parent.parent:
        dir_match = QUARTER_IN_DIR_PATTERN.search(parent.name)
        if dir_match:
            return f"{year}Q{dir_match.group(1)}"
        parent = parent.parent
    return year


@dataclass
class DiscoveryResult:
    """发现结果：成功解析的报告 + 无法识别的文件。"""

    reports: list[dict] = field(default_factory=list)
    unmatched: list[dict] = field(default_factory=list)


@dataclass
class FundNameIndex:
    """Longest-first fund name → code lookup built from registry and prefixed reports."""

    entries: list[tuple[str, str]] = field(default_factory=list)

    @classmethod
    def build(cls, registry: FundRegistry, report_dir: Path) -> FundNameIndex:
        names_by_code: dict[str, set[str]] = defaultdict(set)
        for code, info in registry.funds.items():
            if info.fund_name:
                names_by_code[code].add(info.fund_name)

        for file_path in report_dir.rglob("*.docx"):
            match = LEGAL_NAME_PATTERN.search(file_path.name)
            if match:
                names_by_code[match.group(1)].add(match.group(2))

        entries: list[tuple[str, str]] = []
        for code, names in names_by_code.items():
            for name in names:
                normalized = normalize_report_text(name)
                if normalized:
                    entries.append((normalized, code))
        entries.sort(key=lambda item: len(item[0]), reverse=True)
        return cls(entries=entries)

    def match_code(self, filename: str) -> str | None:
        stem = normalize_report_text(Path(filename).stem)
        best_len = 0
        candidates: set[str] = set()
        for name, code in self.entries:
            if name not in stem:
                continue
            if len(name) > best_len:
                best_len = len(name)
                candidates = {code}
            elif len(name) == best_len:
                candidates.add(code)
        if len(candidates) != 1:
            return None
        return next(iter(candidates))


def discover_reports(
    report_dir: Path,
    registry: FundRegistry | None = None,
) -> DiscoveryResult:
    """Discover parseable reports under report_dir.

    Strategy:
    1. Prefer explicit fund code prefix: 《001028_...》
    2. Fall back to longest fund-name substring match (registry + prefixed legal names)

    Files that cannot be resolved are returned in ``unmatched`` instead of being
    silently dropped, so callers can surface them in batch summaries.
    """
    report_dir = Path(report_dir)
    name_index = FundNameIndex.build(registry, report_dir) if registry else None

    reports: list[dict] = []
    unmatched: list[dict] = []
    for file_path in sorted(report_dir.rglob("*.docx")):
        year_match = YEAR_PATTERN.search(file_path.name)
        if not year_match:
            unmatched.append({
                "path": file_path,
                "reason": "no_year",
            })
            continue

        fund_code: str | None = None
        code_match = CODE_PREFIX_PATTERN.search(file_path.name)
        if code_match:
            fund_code = code_match.group(1)
        elif name_index is not None:
            fund_code = name_index.match_code(file_path.name)

        if not fund_code:
            unmatched.append({
                "path": file_path,
                "reason": "no_fund_match",
            })
            continue

        reports.append({
            "path": file_path,
            "fund_code": fund_code,
            "period": infer_period(file_path, report_dir),
            "report_type": infer_report_type(file_path, report_dir),
        })
    return DiscoveryResult(reports=reports, unmatched=unmatched)
