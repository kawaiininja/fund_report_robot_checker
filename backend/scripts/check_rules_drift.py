#!/usr/bin/env python3
"""xlsx ↔ DB 规则漂移校验（模块迁移方案 V2 §4.1）。

DB 是规则的唯一事实源；xlsx 仅作导入/导出与 CLI 离线输入。本脚本将 DB 各规则表
经 db_sheet_crud 导出为内存结构，与权威 xlsx 逐 sheet 比对（表头 + 行内容多重集），
输出漂移报告。退出码 0=无漂移，1=有漂移/文件缺失/异常——可接入 CI 或周检。

用法:
    cd backend && PYTHONPATH=. python scripts/check_rules_drift.py
    cd backend && PYTHONPATH=. python scripts/check_rules_drift.py --xlsx-dir ../docs/rule_engine --out drift_report.md
"""
from __future__ import annotations

import argparse
import io
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import openpyxl
from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.core.db_sheet_crud import SheetConfig, export_sheet_to_bytes
from app.routers.account_extraction_rules import SHEET_CONFIGS as ACCOUNT_SHEETS
from app.routers.extraction_rules import SHEET_CONFIGS as EXTRACTION_SHEETS
from app.routers.fund_info import SHEET_CONFIGS as FUND_SHEETS
from app.routers.reconciliation_rules_excel import SHEET_CONFIGS as RECON_SHEETS

DEFAULT_XLSX_DIR = Path(__file__).resolve().parents[2] / "docs" / "rule_engine"

# 权威 xlsx → 该文件承载的 SheetConfig 集合（sheet 名即配置键）
XLSX_SHEET_GROUPS: list[tuple[str, dict[str, SheetConfig]]] = [
    ("表格提取规则表.xlsx", EXTRACTION_SHEETS),
    ("勾稽规则表.xlsx", RECON_SHEETS),
    ("基金信息表.xlsx", FUND_SHEETS),
    ("账务数据提取规则表.xlsx", ACCOUNT_SHEETS),
]

SAMPLE_LIMIT = 5


def normalize_cell(value) -> str:
    """单元格归一：None→""；整数值浮点→整数字符串；字符串去首尾空白。"""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else repr(value)
    return str(value).strip()


def rows_from_worksheet(ws) -> tuple[list[str], Counter]:
    """读取一个 sheet：表头行 + 数据行多重集（跳过全空行）。"""
    rows = ws.iter_rows(values_only=True)
    try:
        header = [normalize_cell(c) for c in next(rows)]
    except StopIteration:
        return [], Counter()
    data = Counter()
    for row in rows:
        cells = tuple(normalize_cell(c) for c in row[: len(header)])
        if any(cells):
            data[cells] += 1
    return header, data


def rows_from_db(db: Session, config: SheetConfig) -> tuple[list[str], Counter]:
    """DB 表经 db_sheet_crud 导出（与 Web 端导出同一路径），读回为同一结构。"""
    content = export_sheet_to_bytes(db, config)
    wb = openpyxl.load_workbook(io.BytesIO(content))
    ws = wb.active
    result = rows_from_worksheet(ws)
    wb.close()
    return result


@dataclass
class SheetDrift:
    xlsx_file: str
    sheet: str
    error: str = ""  # 文件/sheet 缺失等结构性问题
    header_match: bool = True
    xlsx_count: int = 0
    db_count: int = 0
    only_in_xlsx: list[tuple] = field(default_factory=list)
    only_in_db: list[tuple] = field(default_factory=list)

    @property
    def has_drift(self) -> bool:
        return bool(
            self.error
            or not self.header_match
            or self.only_in_xlsx
            or self.only_in_db
        )


def compare_sheet(
    db: Session, xlsx_file: str, sheet: str, config: SheetConfig, wb
) -> SheetDrift:
    drift = SheetDrift(xlsx_file=xlsx_file, sheet=sheet)
    if sheet not in wb.sheetnames:
        drift.error = f"xlsx 缺少 sheet: {sheet}"
        return drift

    xlsx_header, xlsx_rows = rows_from_worksheet(wb[sheet])
    db_header, db_rows = rows_from_db(db, config)

    drift.header_match = xlsx_header == db_header
    drift.xlsx_count = sum(xlsx_rows.values())
    drift.db_count = sum(db_rows.values())
    drift.only_in_xlsx = list((xlsx_rows - db_rows).elements())[:SAMPLE_LIMIT]
    drift.only_in_db = list((db_rows - xlsx_rows).elements())[:SAMPLE_LIMIT]
    return drift


def run_check(db: Session, xlsx_dir: Path) -> list[SheetDrift]:
    results: list[SheetDrift] = []
    for filename, configs in XLSX_SHEET_GROUPS:
        path = xlsx_dir / filename
        if not path.is_file():
            for sheet in configs:
                results.append(
                    SheetDrift(xlsx_file=filename, sheet=sheet, error=f"权威 xlsx 缺失: {path}")
                )
            continue
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        for sheet, config in configs.items():
            results.append(compare_sheet(db, filename, sheet, config, wb))
        wb.close()
    return results


def format_report(results: list[SheetDrift]) -> str:
    lines = ["# xlsx ↔ DB 规则漂移报告", ""]
    clean = 0
    for r in results:
        if not r.has_drift:
            clean += 1
            lines.append(f"- ✅ `{r.xlsx_file}` / `{r.sheet}`：一致（{r.db_count} 行）")
            continue
        lines.append(f"- ❌ `{r.xlsx_file}` / `{r.sheet}`：")
        if r.error:
            lines.append(f"  - {r.error}")
            continue
        if not r.header_match:
            lines.append("  - 表头不一致")
        lines.append(f"  - 行数：xlsx={r.xlsx_count}，DB={r.db_count}")
        for row in r.only_in_xlsx:
            lines.append(f"  - 仅 xlsx 有: {row}")
        for row in r.only_in_db:
            lines.append(f"  - 仅 DB 有: {row}")
    lines.insert(1, f"共 {len(results)} 个 sheet，{clean} 个一致，{len(results) - clean} 个漂移\n")
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="xlsx ↔ DB 规则漂移校验")
    parser.add_argument("--xlsx-dir", type=Path, default=DEFAULT_XLSX_DIR)
    parser.add_argument("--out", type=Path, default=None, help="可选：漂移报告输出路径")
    args = parser.parse_args()

    db = SessionLocal()
    try:
        results = run_check(db, args.xlsx_dir)
    finally:
        db.close()

    report = format_report(results)
    print(report)
    if args.out:
        args.out.write_text(report, encoding="utf-8")
    return 1 if any(r.has_drift for r in results) else 0


if __name__ == "__main__":
    sys.exit(main())
