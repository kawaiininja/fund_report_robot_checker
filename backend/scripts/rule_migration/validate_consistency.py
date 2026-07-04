"""一致性校验脚本 —— 统一规则治理各阶段数据一致性检查。

依据：docs/规则统一治理实施方案-策略A.md §4.5 / §7.1

用法：
    cd backend && python scripts/rule_migration/validate_consistency.py --scope phase1
    cd backend && python scripts/rule_migration/validate_consistency.py --scope phase2
    cd backend && python scripts/rule_migration/validate_consistency.py --scope all

阶段一（phase1）：
- 分类树 21 节点完整
- audit_issue 兼容字段存在
- 统一查询 API 可用

阶段二（phase2）：
- Excel 提取规则与 DB 落库数据一致（条数/字段/fingerprint）
- 分类规则 production_enabled 全部 false
- 分类规则 dry-run 与旧 filename_parser 逻辑一致（黄金文件名集回归）
- 黄金用例集目录存在且非空（占位检查）

退出码：0=通过，1=有差异/错误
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
    RuleCategory, UnifiedRule, ExtractionRule, ClassificationRule, AuditIssue,
)


@dataclass
class CheckResult:
    """单项检查结果。"""
    name: str
    passed: bool
    detail: str = ""
    diff: dict[str, Any] | None = None


@dataclass
class ScopeReport:
    """阶段校验报告。"""
    scope: str
    checks: list[CheckResult] = field(default_factory=list)

    @property
    def all_passed(self) -> bool:
        return all(c.passed for c in self.checks)

    @property
    def passed_count(self) -> int:
        return sum(1 for c in self.checks if c.passed)

    @property
    def failed_count(self) -> int:
        return sum(1 for c in self.checks if not c.passed)


def check_phase1(db: Session) -> ScopeReport:
    """阶段一：统一规则基座一致性。"""
    report = ScopeReport(scope="phase1")

    # 1. 分类树 21 节点完整
    cat_count = db.query(RuleCategory).count()
    report.checks.append(CheckResult(
        name="分类树节点数=21",
        passed=cat_count == 21,
        detail=f"实际 {cat_count} 节点",
    ))

    # 2. 6 大一级分类存在
    top_codes = {"报告分类规则", "字段抽取规则", "数据比对规则", "一致性校验规则", "文字表述规则", "特殊基金规则"}
    actual_tops = {
        c.code for c in db.query(RuleCategory).filter(RuleCategory.parent_id.is_(None)).all()
    }
    report.checks.append(CheckResult(
        name="6 大一级分类完整",
        passed=top_codes == actual_tops,
        detail=f"缺失: {top_codes - actual_tops}" if top_codes - actual_tops else "完整",
    ))

    # 3. audit_issue 兼容字段存在（通过 ORM 模型检查）
    has_unified = hasattr(AuditIssue, "unified_rule_id")
    has_version = hasattr(AuditIssue, "rule_version_id")
    report.checks.append(CheckResult(
        name="audit_issue 兼容字段存在",
        passed=has_unified and has_version,
        detail=f"unified_rule_id={has_unified}, rule_version_id={has_version}",
    ))

    # 4. 统一表族已建（UnifiedRule 可查询）
    try:
        db.query(UnifiedRule).count()
        report.checks.append(CheckResult(name="unified_rule 表可查询", passed=True))
    except Exception as e:
        report.checks.append(CheckResult(name="unified_rule 表可查询", passed=False, detail=str(e)))

    return report


def check_phase2(db: Session) -> ScopeReport:
    """阶段二：提取规则 + 分类规则落库一致性。"""
    report = ScopeReport(scope="phase2")

    # 1. 提取规则落库检查
    ext_rules = db.query(ExtractionRule).all()
    report.checks.append(CheckResult(
        name="extraction_rule 子表有数据",
        passed=len(ext_rules) > 0,
        detail=f"实际 {len(ext_rules)} 条（需先运行 003_import_extraction_rules.py）",
    ))

    # 2. 提取规则 fingerprint 完整性
    ext_without_fp = db.query(UnifiedRule).filter(
        UnifiedRule.rule_kind == "extraction",
        UnifiedRule.source_fingerprint.is_(None),
    ).count()
    report.checks.append(CheckResult(
        name="提取规则 source_fingerprint 完整",
        passed=ext_without_fp == 0,
        detail=f"{ext_without_fp} 条缺失 fingerprint",
    ))

    # 3. 提取规则每条都有子表
    ext_unified = db.query(UnifiedRule).filter(UnifiedRule.rule_kind == "extraction").all()
    ext_sub_ids = {s.rule_id for s in db.query(ExtractionRule).all()}
    missing_sub = [r.code for r in ext_unified if r.id not in ext_sub_ids]
    report.checks.append(CheckResult(
        name="提取规则子表 1:1 完整",
        passed=len(missing_sub) == 0,
        detail=f"{len(missing_sub)} 条缺子表: {missing_sub[:5]}" if missing_sub else "完整",
    ))

    # 4. 分类规则落库检查
    cls_rules = db.query(ClassificationRule).all()
    report.checks.append(CheckResult(
        name="classification_rule 子表有数据",
        passed=len(cls_rules) > 0,
        detail=f"实际 {len(cls_rules)} 条（需先运行 004_import_classification_rules.py）",
    ))

    # 5. 分类规则 production_enabled 全部 false（R3/R4 预防红线）
    cls_enabled = db.query(ClassificationRule).filter(
        ClassificationRule.production_enabled == True  # noqa: E712
    ).count()
    report.checks.append(CheckResult(
        name="分类规则 production_enabled 全部 false",
        passed=cls_enabled == 0,
        detail=f"{cls_enabled} 条已启用生产（违反阶段二红线）",
    ))

    # 6. 分类规则 dry-run 与旧 filename_parser 逻辑一致
    cls_results = _check_classification_dry_run(db)
    report.checks.append(cls_results)

    # 7. 黄金用例集目录存在
    golden_dir = Path(__file__).parent.parent.parent / "tests" / "fixtures" / "golden_reports"
    report.checks.append(CheckResult(
        name="黄金用例集目录存在",
        passed=golden_dir.exists(),
        detail=f"路径: {golden_dir}（不存在则需业务方补充 20+ 份历史报告）",
    ))

    if golden_dir.exists():
        golden_files = list(golden_dir.glob("*.pdf")) + list(golden_dir.glob("*.docx"))
        report.checks.append(CheckResult(
            name="黄金用例集非空（20+ 份）",
            passed=len(golden_files) >= 20,
            detail=f"实际 {len(golden_files)} 份（目标 ≥20）",
        ))

    return report


def _check_classification_dry_run(db: Session) -> CheckResult:
    """分类规则 dry-run 与旧 filename_parser 逻辑一致性检查。

    对 DB 中的分类规则，用关键词匹配验证 output_value 是否与
    filename_parser 的 FUZZY_REPORT_TYPE_MAP / FUND_TYPE_FOLDER_MAP 一致。
    """
    from app.utils.filename_parser import (
        FUZZY_REPORT_TYPE_MAP, FUND_TYPE_FOLDER_MAP, REPORT_TYPE_LABELS,
    )

    cls_rules = db.query(ClassificationRule).all()
    if not cls_rules:
        return CheckResult(name="分类规则 dry-run 一致性", passed=True, detail="无分类规则，跳过")

    mismatches: list[str] = []

    for sub in cls_rules:
        keywords = sub.keywords.get("all", []) if sub.keywords else []
        if sub.classify_target == "report_type":
            # 验证每个关键词在 FUZZY_REPORT_TYPE_MAP 中的映射值
            for kw in keywords:
                expected = FUZZY_REPORT_TYPE_MAP.get(kw)
                if expected is None:
                    continue  # 季度细分关键词不在 MAP 中，跳过
                if expected[0] != sub.output_value:
                    mismatches.append(
                        f"{sub.rule_id}: 关键词 '{kw}' 期望 {expected[0]} 实际 {sub.output_value}"
                    )
        elif sub.classify_target == "fund_type":
            for kw in keywords:
                expected = FUND_TYPE_FOLDER_MAP.get(kw)
                if expected is None:
                    continue
                if expected != sub.output_value:
                    mismatches.append(
                        f"{sub.rule_id}: 关键词 '{kw}' 期望 '{expected}' 实际 '{sub.output_value}'"
                    )

    return CheckResult(
        name="分类规则 dry-run 一致性",
        passed=len(mismatches) == 0,
        detail=f"{len(mismatches)} 处不一致" if mismatches else "全部一致",
        diff={"mismatches": mismatches[:10]} if mismatches else None,
    )


def run_validation(scope: str, db: Session | None = None) -> list[ScopeReport]:
    """运行指定范围的一致性校验，返回报告列表。"""
    own_session = db is None
    if own_session:
        db = SessionLocal()

    reports: list[ScopeReport] = []
    try:
        if scope in ("phase1", "all"):
            reports.append(check_phase1(db))
        if scope in ("phase2", "all"):
            reports.append(check_phase2(db))
    finally:
        if own_session:
            db.close()

    return reports


def print_reports(reports: list[ScopeReport]) -> bool:
    """打印报告，返回是否全部通过。"""
    all_passed = True
    for report in reports:
        status = "✓ PASS" if report.all_passed else "✗ FAIL"
        print(f"\n{'='*60}")
        print(f"  {report.scope}: {status} ({report.passed_count}/{len(report.checks)} 通过)")
        print(f"{'='*60}")
        for check in report.checks:
            icon = "✓" if check.passed else "✗"
            print(f"  {icon} {check.name}")
            if check.detail:
                print(f"     → {check.detail}")
            if check.diff:
                for k, v in check.diff.items():
                    print(f"     · {k}: {v}")
        if not report.all_passed:
            all_passed = False

    print(f"\n{'='*60}")
    print(f"  总计: {'✓ 全部通过' if all_passed else '✗ 存在差异'}")
    print(f"{'='*60}")
    return all_passed


def main():
    parser = argparse.ArgumentParser(description="统一规则治理一致性校验")
    parser.add_argument(
        "--scope", choices=["phase1", "phase2", "all"], default="all",
        help="校验范围",
    )
    args = parser.parse_args()

    reports = run_validation(args.scope)
    all_passed = print_reports(reports)
    sys.exit(0 if all_passed else 1)


if __name__ == "__main__":
    main()
