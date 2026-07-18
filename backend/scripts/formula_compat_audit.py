#!/usr/bin/env python3
"""勾稽公式兼容性审计（P0）

用法:
    python backend/scripts/formula_compat_audit.py [--xlsx PATH] [--out-dir DIR]

流程:
    1. 原始解析: 每条公式直接交给 FormulaParser
    2. 归一化后解析: 全角→半角、空白/换行收敛、round 大小写归一
    3. 失败项按错误类型 + 语法模式分类, 抽样展示
产出:
    <out-dir>/formula_compat_report.md  审计报告
    <out-dir>/formula_compat_failures.csv  失败公式清单(供 P1 逐条处置)
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
from collections import Counter, defaultdict
from pathlib import Path

_BACKEND = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(_BACKEND / "src"))

import openpyxl  # noqa: E402

from fund_extractor.reconciliation.formula_parser import (  # noqa: E402
    FormulaParseError,
    FormulaParser,
)

RULE_SHEETS = ["当期勾稽", "跨期勾稽", "审计报告勾稽", "账务数据勾稽"]
FORMULA_HEADER = "勾稽公式"

_FULLWIDTH_MAP = str.maketrans({
    "（": "(", "）": ")", "＋": "+", "－": "-", "，": ",",
    "＝": "=", "＞": ">", "＜": "<", "　": " ",
})


def normalize(formula: str) -> str:
    """归一化预处理: 全角→半角、换行/连续空白收敛为空格、round 大小写归一。"""
    text = formula.translate(_FULLWIDTH_MAP)
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"(?i)\bround\s*\(", "ROUND(", text)
    return text


def classify_failure(formula: str, error: str) -> str:
    """按错误消息 + 公式形态给出处置方向分类。"""
    if "unsupported function" in error:
        return "字段引用含括号被误识别为函数调用"
    if "no '=' found" in error:
        return "缺少等号(可能非等式或格式错误)"
    if "multiple top-level '='" in error:
        return "多个顶层等号"
    if "unmatched" in error:
        return "括号不配对"
    if "invalid number" in error:
        return "数字格式异常"
    if re.search(r"[×*]", formula):
        return "含乘法运算符(引擎不支持)"
    return f"其他: {error[:40]}"


def iter_formulas(xlsx_path: Path):
    wb = openpyxl.load_workbook(xlsx_path, read_only=True)
    for sheet in RULE_SHEETS:
        if sheet not in wb.sheetnames:
            continue
        ws = wb[sheet]
        rows = ws.iter_rows(values_only=True)
        header = [str(c).strip() if c else "" for c in next(rows)]
        try:
            col = header.index(FORMULA_HEADER)
        except ValueError:
            continue
        for idx, row in enumerate(rows, start=2):
            value = row[col] if col < len(row) else None
            if value and str(value).strip():
                yield sheet, idx, str(value).strip()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--xlsx",
        default=str(_BACKEND.parent / "docs" / "rule_engine" / "勾稽规则表.xlsx"),
        help="勾稽规则表路径(默认目标项目标准化版本)",
    )
    parser.add_argument(
        "--out-dir",
        default=str(_BACKEND.parent / "docs" / "migration"),
        help="报告输出目录",
    )
    args = parser.parse_args()

    xlsx_path = Path(args.xlsx)
    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    fp = FormulaParser()
    total = 0
    raw_ok = 0
    norm_fixed = 0
    failures: list[dict] = []
    per_sheet: dict[str, Counter] = defaultdict(Counter)
    categories: Counter = Counter()
    samples: dict[str, list[str]] = defaultdict(list)

    for sheet, row_no, formula in iter_formulas(xlsx_path):
        total += 1
        per_sheet[sheet]["total"] += 1
        try:
            fp.parse(formula)
            raw_ok += 1
            per_sheet[sheet]["raw_ok"] += 1
            continue
        except FormulaParseError:
            pass
        norm = normalize(formula)
        try:
            fp.parse(norm)
            norm_fixed += 1
            per_sheet[sheet]["norm_fixed"] += 1
            continue
        except FormulaParseError as exc:
            category = classify_failure(norm, str(exc))
            categories[category] += 1
            if len(samples[category]) < 3:
                samples[category].append(f"[{sheet} 行{row_no}] {norm[:100]}")
            failures.append({
                "sheet": sheet, "row": row_no,
                "formula": formula, "normalized": norm,
                "error": str(exc), "category": category,
            })
            per_sheet[sheet]["fail"] += 1

    final_ok = raw_ok + norm_fixed
    rate = final_ok / total * 100 if total else 0.0

    csv_path = out_dir / "formula_compat_failures.csv"
    with csv_path.open("w", newline="", encoding="utf-8-sig") as fh:
        writer = csv.DictWriter(fh, fieldnames=["sheet", "row", "category", "error", "formula", "normalized"])
        writer.writeheader()
        writer.writerows(failures)

    lines = [
        "# P0 公式兼容性审计报告",
        "",
        f"- 规则表: `{xlsx_path}`",
        f"- 公式总数: **{total}**",
        f"- 原始解析通过: **{raw_ok}** ({raw_ok / total * 100:.1f}%)",
        f"- 归一化后新增通过: **{norm_fixed}**",
        f"- 最终通过: **{final_ok}** ({rate:.1f}%)",
        f"- 待处置失败: **{len(failures)}**",
        "",
        "## 分表统计",
        "",
        "| Sheet | 总数 | 原始通过 | 归一化修复 | 失败 |",
        "|-------|------|----------|-----------|------|",
    ]
    for sheet in RULE_SHEETS:
        c = per_sheet.get(sheet)
        if c:
            lines.append(f"| {sheet} | {c['total']} | {c['raw_ok']} | {c['norm_fixed']} | {c['fail']} |")
    lines += ["", "## 失败分类", "", "| 分类 | 数量 |", "|------|------|"]
    for cat, count in categories.most_common():
        lines.append(f"| {cat} | {count} |")
    lines += ["", "## 各分类样例", ""]
    for cat, count in categories.most_common():
        lines.append(f"### {cat} ({count} 条)")
        lines += [f"- `{s}`" for s in samples[cat]]
        lines.append("")
    lines += [
        "## 处置建议",
        "",
        "- **归一化可修复**的公式: 在 xlsx→DB 导入管线中内置同等归一化, 无需逐条改写。",
        "- **字段引用含括号被误识别为函数调用**: 抽样确认是否为同一语法模式, "
        "若是则评估扩展 FormulaParser(允许字段名带括号) 或批量改写公式。",
        "- 其余类别逐条人工处置, 清单见 `formula_compat_failures.csv`。",
    ]

    report_path = out_dir / "formula_compat_report.md"
    report_path.write_text("\n".join(lines), encoding="utf-8")

    print(f"total={total} raw_ok={raw_ok} norm_fixed={norm_fixed} fail={len(failures)} rate={rate:.1f}%")
    print(f"report: {report_path}")
    print(f"failures: {csv_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
