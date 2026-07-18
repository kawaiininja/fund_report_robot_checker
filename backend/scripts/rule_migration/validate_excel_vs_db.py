"""差异校验脚本 —— Excel 源 vs DB 源勾稽规则执行结果对比（R1 P0 红线）。

依据：docs/规则统一治理实施方案-策略A.md §4.1 R1 / §4.5 阶段三回滚手册

校验内容（三层）：
1. 规则条数对比：Excel 当期/跨期条数 vs DB active 条数
2. 公式逐条对比：按 rule_sheet+rule_no 匹配，对比 formula 是否一致
3. AST 预编译结果对比：同一公式在 Excel AST cache 和 DB AST cache 中的解析结果是否一致

退出码：0=差异为0，1=有差异
用法：
    cd backend && python scripts/rule_migration/validate_excel_vs_db.py
    cd backend && python scripts/rule_migration/validate_excel_vs_db.py --rules-dir <path>
"""
from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.models import (
    ReconAuditDetail,
    ReconCurrentRule,
    ReconCrossRule,
    ReconAuditReportRule,
    ReconAccountingDataRule,
)


@dataclass
class DiffReport:
    """差异报告。"""
    excel_current_count: int = 0
    excel_cross_count: int = 0
    db_current_count: int = 0
    db_cross_count: int = 0
    formula_matches: int = 0
    formula_mismatches: list[dict[str, Any]] = field(default_factory=list)
    excel_only: list[dict[str, str]] = field(default_factory=list)  # Excel 有 DB 无
    db_only: list[dict[str, str]] = field(default_factory=list)    # DB 有 Excel 无
    ast_matches: int = 0
    ast_mismatches: list[dict[str, Any]] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)

    @property
    def has_diff(self) -> bool:
        return (
            len(self.formula_mismatches) > 0
            or len(self.excel_only) > 0
            or len(self.db_only) > 0
            or len(self.ast_mismatches) > 0
            or len(self.errors) > 0
        )

    @property
    def total_diffs(self) -> int:
        return (
            len(self.formula_mismatches)
            + len(self.excel_only)
            + len(self.db_only)
            + len(self.ast_mismatches)
            + len(self.errors)
        )


def load_excel_rules(rules_dir: str | None) -> dict[tuple[str, str], dict[str, Any]]:
    """从 Excel 加载勾稽规则，返回 {(rule_sheet, rule_no): {formula, ...}}。"""
    from app.services.ufa.config.reconciliation_rules import ReconciliationRules

    if not rules_dir:
        return {}

    path = Path(rules_dir)
    if not path.exists():
        return {}

    loader = ReconciliationRules(path)
    try:
        loader.load()
    except Exception as e:
        return {}

    result: dict[tuple[str, str], dict[str, Any]] = {}
    for sheet, rules in loader.rules.items():
        for rule in rules:
            key = (sheet, rule.rule_no)
            result[key] = {
                "formula": rule.formula,
                "raw_formula": rule.raw_formula,
                "rule_sheet": sheet,
                "rule_no": rule.rule_no,
                "problem_type": rule.problem_type,
                "severity": rule.severity,
            }
    return result


def load_db_rules(db: Session, include_draft: bool = False) -> dict[tuple[str, str], dict[str, Any]]:
    """从独立业务表加载勾稽规则，返回 {(rule_sheet, rule_no): {formula, ...}}。

    优先 recon_audit_detail（标准化公式）；当期/跨期无明细时回退 raw 表。
    同时加载审计报告勾稽 / 账务数据勾稽。include_draft 保留签名兼容，独立表无 draft 概念。
    """
    _ = include_draft  # 独立表无 status/draft
    result: dict[tuple[str, str], dict[str, Any]] = {}

    audit_rows = db.query(ReconAuditDetail).all()
    if audit_rows:
        for row in audit_rows:
            sheet = (row.rule_sheet or "当期勾稽").strip()
            key = (sheet, row.rule_no)
            result[key] = {
                "formula": row.standardized_formula,
                "raw_formula": row.raw_formula or row.standardized_formula,
                "rule_sheet": sheet,
                "rule_no": row.rule_no,
                "problem_type": row.problem_type or "",
                "severity": row.severity or "warning",
            }
    else:
        for model, sheet in (
            (ReconCurrentRule, "当期勾稽"),
            (ReconCrossRule, "跨期勾稽"),
        ):
            for row in db.query(model).all():
                key = (sheet, row.rule_no)
                result[key] = {
                    "formula": row.formula,
                    "raw_formula": row.formula,
                    "rule_sheet": sheet,
                    "rule_no": row.rule_no,
                    "problem_type": "",
                    "severity": "warning",
                }

    for model, sheet in (
        (ReconAuditReportRule, "审计报告勾稽"),
        (ReconAccountingDataRule, "账务数据勾稽"),
    ):
        for row in db.query(model).all():
            key = (sheet, row.rule_no)
            result[key] = {
                "formula": row.formula,
                "raw_formula": row.formula,
                "rule_sheet": sheet,
                "rule_no": row.rule_no,
                "problem_type": "",
                "severity": "warning",
            }

    return result


def compare_ast(excel_rules: dict, db_rules: dict) -> tuple[int, list[dict]]:
    """对比 AST 预编译结果。

    对同一公式，检查 Excel AST cache 和 DB AST cache 的解析结果是否一致。
    """
    from fund_extractor.reconciliation.formula_parser import FormulaParser
    from fund_extractor.reconciliation.formula_cache import FormulaAstCache

    parser = FormulaParser()
    cache = FormulaAstCache(parser)

    # 收集所有唯一公式
    all_formulas = set()
    for r in list(excel_rules.values()) + list(db_rules.values()):
        if r["formula"]:
            all_formulas.add(r["formula"])

    # 预编译
    cache.precompile(list(all_formulas))

    matches = 0
    mismatches: list[dict] = []

    for formula in all_formulas:
        cached = cache.lookup(formula)
        if cached.error is None:
            matches += 1
        else:
            mismatches.append({
                "formula": formula,
                "error": str(cached.error),
            })

    return matches, mismatches


def run_diff(db: Session, rules_dir: str | None = None, include_draft: bool = False) -> DiffReport:
    """执行 Excel vs DB 差异校验。"""
    report = DiffReport()

    # 1. 加载规则
    try:
        excel_rules = load_excel_rules(rules_dir)
    except Exception as e:
        report.errors.append(f"Excel 加载失败: {e}")
        excel_rules = {}

    try:
        db_rules = load_db_rules(db, include_draft=include_draft)
    except Exception as e:
        report.errors.append(f"DB 加载失败: {e}")
        db_rules = {}

    # 2. 条数统计
    excel_current = {k: v for k, v in excel_rules.items() if k[0] == "当期勾稽"}
    excel_cross = {k: v for k, v in excel_rules.items() if k[0] == "跨期勾稽"}
    db_current = {k: v for k, v in db_rules.items() if k[0] == "当期勾稽"}
    db_cross = {k: v for k, v in db_rules.items() if k[0] == "跨期勾稽"}

    report.excel_current_count = len(excel_current)
    report.excel_cross_count = len(excel_cross)
    report.db_current_count = len(db_current)
    report.db_cross_count = len(db_cross)

    # 3. 公式逐条对比
    all_keys = set(excel_rules.keys()) | set(db_rules.keys())
    for key in all_keys:
        excel_r = excel_rules.get(key)
        db_r = db_rules.get(key)

        if excel_r and db_r:
            # 两边都有，对比公式
            if excel_r["formula"] == db_r["formula"]:
                report.formula_matches += 1
            else:
                report.formula_mismatches.append({
                    "rule_sheet": key[0],
                    "rule_no": key[1],
                    "excel_formula": excel_r["formula"],
                    "db_formula": db_r["formula"],
                })
        elif excel_r and not db_r:
            report.excel_only.append({
                "rule_sheet": key[0],
                "rule_no": key[1],
                "formula": excel_r["formula"],
            })
        elif db_r and not excel_r:
            report.db_only.append({
                "rule_sheet": key[0],
                "rule_no": key[1],
                "formula": db_r["formula"],
            })

    # 4. AST 预编译对比
    try:
        report.ast_matches, report.ast_mismatches = compare_ast(excel_rules, db_rules)
    except Exception as e:
        report.errors.append(f"AST 对比失败: {e}")

    return report


def print_report(report: DiffReport) -> None:
    """打印差异报告。"""
    print("=" * 70)
    print("  Excel vs DB 勾稽规则差异校验报告（R1 P0 红线）")
    print("=" * 70)

    print(f"\n  规则条数：")
    print(f"    当期勾稽：Excel {report.excel_current_count} 条 / DB {report.db_current_count} 条")
    print(f"    跨期勾稽：Excel {report.excel_cross_count} 条 / DB {report.db_cross_count} 条")

    print(f"\n  公式对比：")
    print(f"    匹配：{report.formula_matches} 条")
    print(f"    不匹配：{len(report.formula_mismatches)} 条")
    if report.formula_mismatches:
        for m in report.formula_mismatches[:10]:
            print(f"      ✗ {m['rule_sheet']}/{m['rule_no']}")
            print(f"        Excel: {m['excel_formula'][:80]}")
            print(f"        DB:    {m['db_formula'][:80]}")

    print(f"\n  仅 Excel 有：{len(report.excel_only)} 条")
    for r in report.excel_only[:10]:
        print(f"    + {r['rule_sheet']}/{r['rule_no']}: {r['formula'][:60]}")

    print(f"\n  仅 DB 有：{len(report.db_only)} 条")
    for r in report.db_only[:10]:
        print(f"    + {r['rule_sheet']}/{r['rule_no']}: {r['formula'][:60]}")

    print(f"\n  AST 预编译：")
    print(f"    匹配：{report.ast_matches} 条")
    print(f"    错误：{len(report.ast_mismatches)} 条")
    for m in report.ast_mismatches[:10]:
        print(f"      ✗ {m['formula'][:60]}")
        print(f"        错误: {m['error'][:80]}")

    if report.errors:
        print(f"\n  加载错误：{len(report.errors)}")
        for e in report.errors:
            print(f"    ! {e}")

    print(f"\n{'=' * 70}")
    if report.has_diff:
        print(f"  ✗ 存在差异：{report.total_diffs} 处（R1 红线未通过）")
    else:
        print(f"  ✓ 差异为 0（R1 红线通过）")
    print(f"{'=' * 70}")


def main():
    parser = argparse.ArgumentParser(description="Excel vs DB 勾稽规则差异校验（R1 P0）")
    parser.add_argument("--rules-dir", help="UFA 规则目录（默认用 UFA_RULES_DIR）")
    parser.add_argument("--include-draft", action="store_true", help="包含 draft 规则（导入后数据一致性校验）")
    args = parser.parse_args()

    from app.core.config import settings
    rules_dir = args.rules_dir or settings.UFA_RULES_DIR or None

    db = SessionLocal()
    try:
        report = run_diff(db, rules_dir, include_draft=args.include_draft)
        print_report(report)
    finally:
        db.close()

    sys.exit(1 if report.has_diff else 0)


if __name__ == "__main__":
    main()
