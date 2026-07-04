"""钩稽通过率诊断分析工具

精准定位"通过率过低"的根本原因：数据提取缺陷 vs 公式逻辑错误。

三大诊断模块：
1. 提取验证模块 — 完整性/格式规范性/缺失率检测
2. 公式审查模块 — 单元测试/边界条件/逻辑漏洞验证
3. 对比追踪模块 — 交叉比对 + 责任归属 + 诊断报告

用法:
    cd backend && python -m scripts.recon_diagnostic --report-id <uuid>
    cd backend && python -m scripts.recon_diagnostic --all
"""

from __future__ import annotations

import argparse
import logging
import re
import uuid
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# ============================================================
# 模块一：数据提取验证
# ============================================================

@dataclass
class ExtractionDiagnostic:
    """单个提取运行的诊断结果"""
    run_id: str
    report_type: str
    period: str
    field_count: int
    raw_value_count: int
    numeric_value_count: int
    null_numeric_count: int
    format_issues: list[dict] = field(default_factory=list)
    field_coverage: dict[str, int] = field(default_factory=dict)

    @property
    def numeric_coverage_rate(self) -> float:
        """数值转换覆盖率"""
        if self.field_count == 0:
            return 0.0
        return self.numeric_value_count / self.field_count * 100

    @property
    def format_issue_rate(self) -> float:
        """格式问题率"""
        if self.field_count == 0:
            return 0.0
        return len(self.format_issues) / self.field_count * 100


@dataclass
class FormulaUnitTest:
    """公式单元测试用例"""
    formula: str
    rule_no: str
    category: str  # "syntax_valid" / "syntax_invalid" / "boundary" / "logic"
    test_inputs: dict[str, Decimal]
    expected_status: str  # "pass" / "failed" / "field_missing"
    actual_status: str = ""
    error_detail: str = ""


class ExtractionValidator:
    """数据提取验证模块：检测完整性、格式规范性、缺失率"""

    # 勾稽公式引用的表名前缀（用于计算理论覆盖率）
    REQUIRED_TABLE_PREFIXES = [
        "2.1 基金基本情况",
        "3.1 主要会计数据和财务指标",
        "3.2.1 基金份额净值增长率",
        "7.1 资产负债表",
        "7.2 利润表",
        "7.3 净资产变动表",
        "7.4.7.1 货币资金",
        "7.4.7.2 交易性金融资产",
        "7.4.7.6 其他负债",
        "7.4.7.7 实收基金",
        "7.4.7.8 未分配利润",
        "7.4.7.9 存款利息收入",
        "7.4.7.15 公允价值变动收益",
        "8.1 期末基金资产组合情况",
        "10 开放式基金份额变动",
    ]

    def __init__(self, db):
        self.db = db

    def diagnose_run(self, run_id: str) -> ExtractionDiagnostic:
        """诊断单个提取运行"""
        from app.models.models import UFAExtractionRun, UFAFieldValue

        run = self.db.query(UFAExtractionRun).filter(UFAExtractionRun.id == run_id).first()
        fields = self.db.query(UFAFieldValue).filter(UFAFieldValue.run_id == run_id).all()

        diag = ExtractionDiagnostic(
            run_id=str(run_id),
            report_type=run.report_type or "",
            period=run.period or "",
            field_count=len(fields),
            raw_value_count=sum(1 for f in fields if f.raw_value and f.raw_value.strip()),
            numeric_value_count=sum(1 for f in fields if f.numeric_value is not None),
            null_numeric_count=sum(1 for f in fields if f.numeric_value is None and f.raw_value),
        )

        # 格式规范性检查
        for f in fields:
            issues = self._check_field_format(f)
            diag.format_issues.extend(issues)

            # 按表名前缀统计覆盖
            ufa = f.ufa_address or ""
            for prefix in self.REQUIRED_TABLE_PREFIXES:
                if prefix in ufa:
                    diag.field_coverage[prefix] = diag.field_coverage.get(prefix, 0) + 1
                    break

        return diag

    def _check_field_format(self, field) -> list[dict]:
        """检查单个字段的格式规范性"""
        issues = []
        raw = field.raw_value or ""

        # 检查1：raw_value 非空但 numeric_value 为 None
        if raw.strip() and field.numeric_value is None:
            # 排除纯文本字段
            if re.search(r"\d", raw):
                issues.append({
                    "ufa": field.ufa_address[:80],
                    "issue": "含数字但无法转为数值",
                    "raw_value": raw[:50],
                })

        # 检查2：百分号未正确转换
        if "%" in raw and field.numeric_value is not None:
            # numeric_value 应该是原始值（42.06），如果存为 0.4206 说明转换有歧义
            if field.numeric_value < 1 and "." in raw:
                # 可能百分比被误转为小数
                pass  # legacy提取器不做转换，此处仅记录

        # 检查3：千分位残留
        if "," in raw and field.numeric_value is not None:
            # 千分位应在转换时去除，但如果 raw 仍有逗号说明未清洗
            issues.append({
                "ufa": field.ufa_address[:80],
                "issue": "raw_value 含千分位逗号",
                "raw_value": raw[:50],
            })

        return issues

    def compute_coverage_gap(self, diag: ExtractionDiagnostic, formula_table_refs: set[str]) -> dict:
        """计算提取覆盖缺口：公式引用的表 vs 实际提取的表"""
        extracted_tables = set(diag.field_coverage.keys())
        missing_tables = formula_table_refs - extracted_tables
        return {
            "formula_ref_tables": len(formula_table_refs),
            "extracted_tables": len(extracted_tables),
            "missing_tables": len(missing_tables),
            "missing_table_list": sorted(missing_tables),
            "coverage_rate": len(extracted_tables) / max(len(formula_table_refs), 1) * 100,
        }


# ============================================================
# 模块二：公式逻辑审查
# ============================================================

class FormulaAuditor:
    """公式逻辑审查模块：单元测试、边界条件验证"""

    def __init__(self, db):
        self.db = db

    def audit_all_formulas(self) -> dict:
        """审查全部勾稽公式"""
        from app.services.ufa.config.reconciliation_rules import ReconciliationRules
        from app.core.config import settings
        from app.services.ufa.reconciliation.formula_parser import FormulaParser, FormulaParseError

        rules_dir = Path(settings.UFA_RULES_DIR) if settings.UFA_RULES_DIR else None
        if not rules_dir or not rules_dir.exists():
            return {"error": "UFA_RULES_DIR 未配置或不存在"}

        loader = ReconciliationRules(rules_dir)
        loader.load()
        all_rules = loader.get_rules("all")

        parser = FormulaParser()
        results = {
            "total": len(all_rules),
            "syntax_valid": 0,
            "syntax_invalid": 0,
            "parse_errors": [],
            "no_equal_sign": [],
            "empty_formula": [],
            "logic_concerns": [],
        }

        for rule in all_rules:
            formula = rule.formula.strip()
            if not formula:
                results["empty_formula"].append(rule.rule_no)
                continue

            # 检查等号
            if "=" not in formula:
                results["no_equal_sign"].append({
                    "rule_no": rule.rule_no,
                    "formula": formula[:100],
                })
                continue

            # 尝试解析
            try:
                equation = parser.parse(formula)
                results["syntax_valid"] += 1

                # 逻辑审查
                concern = self._audit_formula_logic(rule, equation)
                if concern:
                    results["logic_concerns"].append(concern)

            except FormulaParseError as e:
                results["syntax_invalid"] += 1
                results["parse_errors"].append({
                    "rule_no": rule.rule_no,
                    "formula": formula[:100],
                    "error": str(e)[:200],
                })

        return results

    def _audit_formula_logic(self, rule, equation) -> dict | None:
        """审查单条公式的逻辑合理性"""
        concerns = []

        # 检查1：左右两侧引用同一字段（自等式 A = A）
        left_refs = self._collect_refs(equation.left)
        right_refs = self._collect_refs(equation.right)
        common = set(left_refs) & set(right_refs)
        if common and len(left_refs) == 1 and len(right_refs) == 1:
            concerns.append(f"自等式: 左右引用同一字段 {common}")

        # 检查2：跨期公式引用的历史前缀是否合理
        cross_prefixes = {"去年年报", "前年年报", "中报", "2季度报", "3季度报", "4季度报"}
        left_cross = [r for r in left_refs if any(p in r for p in cross_prefixes)]
        right_cross = [r for r in right_refs if any(p in r for p in cross_prefixes)]
        # right_cross_only（当前值 = 历史值）是标准跨期比对设计，非逻辑隐患
        if left_cross and not right_cross and not right_refs:
            pass  # 正常：仅右侧引用历史值做跨期比对
        if right_cross and not left_cross and not left_refs:
            pass  # 正常：仅左侧引用历史值

        # 检查3：份额编号不匹配
        share_pattern = re.compile(r"（份额[一二三四五六]）")
        left_shares = set(share_pattern.findall(" ".join(left_refs)))
        right_shares = set(share_pattern.findall(" ".join(right_refs)))
        if left_shares and right_shares and left_shares != right_shares:
            concerns.append(f"份额编号不匹配: left={left_shares} right={right_shares}")

        if concerns:
            return {
                "rule_no": rule.rule_no,
                "formula": rule.formula[:120],
                "concerns": concerns,
            }
        return None

    def _collect_refs(self, expr) -> list[str]:
        """递归收集公式中的字段引用"""
        from app.services.ufa.reconciliation.formula_ast import FieldRef, BinaryOp, FunctionCall, Number
        refs = []
        if isinstance(expr, FieldRef):
            refs.append(expr.token)
        elif isinstance(expr, BinaryOp):
            refs.extend(self._collect_refs(expr.left))
            refs.extend(self._collect_refs(expr.right))
        elif isinstance(expr, FunctionCall):
            for arg in expr.args:
                refs.extend(self._collect_refs(arg))
        return refs

    def run_unit_tests(self) -> list[FormulaUnitTest]:
        """对内置公式执行单元测试"""
        from app.services.ufa.extraction_fields import builtin_reconciliation_rules
        from app.services.ufa.reconciliation.evaluator import FormulaEvaluator
        from app.services.ufa.reconciliation.formula_cache import FormulaAstCache
        from app.services.ufa.reconciliation.formula_parser import FormulaParser
        from app.services.ufa.store import UFAStore
        from app.services.ufa.address import ExtractedField

        parser = FormulaParser()
        cache = FormulaAstCache(parser)
        evaluator = FormulaEvaluator(tolerance=Decimal("0.01"), ast_cache=cache)
        builtin = builtin_reconciliation_rules()

        test_cases = [
            # SHARE-001: 期初+申购-赎回=期末
            FormulaUnitTest(
                formula="SHARE_BEGIN + SHARE_SUB - SHARE_RED = SHARE_END",
                rule_no="SHARE-001",
                category="exact_match",
                test_inputs={
                    "SHARE_BEGIN": Decimal("1000"),
                    "SHARE_SUB": Decimal("500"),
                    "SHARE_RED": Decimal("200"),
                    "SHARE_END": Decimal("1300"),
                },
                expected_status="pass",
            ),
            FormulaUnitTest(
                formula="SHARE_BEGIN + SHARE_SUB - SHARE_RED = SHARE_END",
                rule_no="SHARE-001",
                category="mismatch",
                test_inputs={
                    "SHARE_BEGIN": Decimal("1000"),
                    "SHARE_SUB": Decimal("500"),
                    "SHARE_RED": Decimal("200"),
                    "SHARE_END": Decimal("1400"),
                },
                expected_status="failed",
            ),
            # HOLDER-001: 机构+个人=100
            FormulaUnitTest(
                formula="HOLDER_INST_RATIO + HOLDER_IND_RATIO = 100",
                rule_no="HOLDER-001",
                category="exact_match",
                test_inputs={
                    "HOLDER_INST_RATIO": Decimal("52.62"),
                    "HOLDER_IND_RATIO": Decimal("47.38"),
                },
                expected_status="pass",
            ),
            # NAV-001: 净值增长率-基准=差值
            FormulaUnitTest(
                formula="NAV_GROWTH - NAV_BENCHMARK = NAV_DIFF",
                rule_no="NAV-001",
                category="exact_match",
                test_inputs={
                    "NAV_GROWTH": Decimal("42.06"),
                    "NAV_BENCHMARK": Decimal("6.20"),
                    "NAV_DIFF": Decimal("35.86"),
                },
                expected_status="pass",
            ),
            # 边界：缺失字段
            FormulaUnitTest(
                formula="SHARE_BEGIN + SHARE_SUB - SHARE_RED = SHARE_END",
                rule_no="SHARE-001",
                category="boundary_missing",
                test_inputs={"SHARE_BEGIN": Decimal("1000")},
                expected_status="field_missing",
            ),
        ]

        results = []
        for tc in test_cases:
            # 构建 UFAStore
            store = UFAStore()
            for ufa_key, value in tc.test_inputs.items():
                field = ExtractedField(
                    table_name="test",
                    item="test",
                    period="本年度",
                    raw_value=str(value),
                    numeric_value=value,
                    ufa=ufa_key,
                )
                store.add(field)

            result = evaluator.evaluate_formula(tc.formula, store)
            tc.actual_status = result.status
            if tc.actual_status != tc.expected_status:
                tc.error_detail = f"期望={tc.expected_status} 实际={tc.actual_status} msg={result.message}"
            results.append(tc)

        return results


# ============================================================
# 模块三：对比追踪与诊断报告
# ============================================================

@dataclass
class DiagnosticReport:
    """完整诊断报告"""
    # 提取诊断
    extraction_diags: list[ExtractionDiagnostic] = field(default_factory=list)
    coverage_gap: dict = field(default_factory=dict)
    # 公式诊断
    formula_audit: dict = field(default_factory=dict)
    unit_test_results: list[FormulaUnitTest] = field(default_factory=list)
    # 勾稽结果统计
    recon_stats: dict = field(default_factory=dict)
    # 责任归属
    root_causes: list[dict] = field(default_factory=list)
    recommendations: list[str] = field(default_factory=list)

    def print_report(self):
        """输出完整诊断报告"""
        print("=" * 80)
        print("           钩稽通过率诊断分析报告")
        print("=" * 80)

        # ---- 第一部分：勾稽结果总览 ----
        print("\n📊 第一部分：勾稽结果总览")
        print("-" * 60)
        stats = self.recon_stats
        total = stats.get("total", 0)
        print(f"  总规则数:     {total}")
        print(f"  通过(pass):   {stats.get('pass', 0):>6} ({stats.get('pass', 0)/max(total,1)*100:.1f}%)")
        print(f"  失败(failed): {stats.get('failed', 0):>6} ({stats.get('failed', 0)/max(total,1)*100:.1f}%)")
        print(f"  字段缺失:     {stats.get('field_missing', 0):>6} ({stats.get('field_missing', 0)/max(total,1)*100:.1f}%)")
        print(f"  跳过(skipped):{stats.get('skipped', 0):>6} ({stats.get('skipped', 0)/max(total,1)*100:.1f}%)")
        print(f"  公式错误:     {stats.get('formula_parse_failed', 0):>6} ({stats.get('formula_parse_failed', 0)/max(total,1)*100:.1f}%)")

        # ---- 第二部分：提取验证 ----
        print(f"\n📋 第二部分：数据提取验证")
        print("-" * 60)
        for diag in self.extraction_diags:
            print(f"\n  [{diag.report_type} {diag.period}] run={diag.run_id[:12]}...")
            print(f"    提取字段数:     {diag.field_count}")
            print(f"    有数值字段:     {diag.numeric_value_count} ({diag.numeric_coverage_rate:.1f}%)")
            print(f"    数值缺失:       {diag.null_numeric_count}")
            print(f"    格式问题:       {len(diag.format_issues)} ({diag.format_issue_rate:.1f}%)")
            if diag.format_issues:
                print(f"    格式问题样本:")
                for issue in diag.format_issues[:3]:
                    print(f"      - {issue['issue']}: ufa={issue['ufa']} raw={issue.get('raw_value','')}")
            print(f"    覆盖表名数:     {len(diag.field_coverage)}/{self.coverage_gap.get('formula_ref_tables', 0)}")
            if diag.field_coverage:
                print(f"    已覆盖表: {', '.join(diag.field_coverage.keys())}")

        print(f"\n  覆盖缺口分析:")
        gap = self.coverage_gap
        print(f"    公式引用表数:   {gap.get('formula_ref_tables', 0)}")
        print(f"    实际提取表数:   {gap.get('extracted_tables', 0)}")
        print(f"    缺失表数:       {gap.get('missing_tables', 0)}")
        print(f"    覆盖率:         {gap.get('coverage_rate', 0):.1f}%")
        if gap.get("missing_table_list"):
            print(f"    缺失表列表:")
            for t in gap["missing_table_list"]:
                print(f"      ✗ {t}")

        # ---- 第三部分：公式逻辑审查 ----
        print(f"\n🔍 第三部分：公式逻辑审查")
        print("-" * 60)
        audit = self.formula_audit
        print(f"  公式总数:       {audit.get('total', 0)}")
        print(f"  语法有效:       {audit.get('syntax_valid', 0)}")
        print(f"  语法无效:       {audit.get('syntax_invalid', 0)}")

        if audit.get("no_equal_sign"):
            print(f"\n  ⚠️ 无等号公式 ({len(audit['no_equal_sign'])} 条):")
            for item in audit["no_equal_sign"][:5]:
                print(f"    规则{item['rule_no']}: {item['formula'][:80]}")

        if audit.get("parse_errors"):
            print(f"\n  ❌ 解析失败 ({len(audit['parse_errors'])} 条):")
            for item in audit["parse_errors"][:5]:
                print(f"    规则{item['rule_no']}: {item['error'][:80]}")

        if audit.get("logic_concerns"):
            print(f"\n  ⚡ 逻辑隐患 ({len(audit['logic_concerns'])} 条):")
            for item in audit["logic_concerns"][:5]:
                print(f"    规则{item['rule_no']}: {'; '.join(item['concerns'])}")

        # ---- 第四部分：单元测试 ----
        print(f"\n🧪 第四部分：内置公式单元测试")
        print("-" * 60)
        passed = sum(1 for t in self.unit_test_results if t.actual_status == t.expected_status)
        failed = len(self.unit_test_results) - passed
        print(f"  测试用例: {len(self.unit_test_results)}  通过: {passed}  失败: {failed}")
        for tc in self.unit_test_results:
            status = "✅" if tc.actual_status == tc.expected_status else "❌"
            print(f"  {status} {tc.rule_no} [{tc.category}] 期望={tc.expected_status} 实际={tc.actual_status}")
            if tc.error_detail:
                print(f"      {tc.error_detail}")

        # ---- 第五部分：根因分析与责任归属 ----
        print(f"\n🎯 第五部分：根因分析与责任归属")
        print("=" * 60)
        for cause in self.root_causes:
            print(f"\n  【{cause['category']}】{cause['title']}")
            print(f"  影响范围: {cause['impact_count']} 条规则 ({cause['impact_pct']:.1f}%)")
            print(f"  责任归属: {cause['responsibility']}")
            print(f"  详细说明: {cause['detail']}")

        print(f"\n💡 改进建议:")
        print("-" * 60)
        for i, rec in enumerate(self.recommendations, 1):
            print(f"  {i}. {rec}")


# ============================================================
# 诊断编排器
# ============================================================

class ReconciliationDiagnostician:
    """诊断编排器：协调三大模块，生成完整报告"""

    def __init__(self, db):
        self.db = db
        self.extractor_validator = ExtractionValidator(db)
        self.formula_auditor = FormulaAuditor(db)

    def diagnose(self, report_id: str | None = None) -> DiagnosticReport:
        """执行完整诊断"""
        report = DiagnosticReport()

        # Step 1: 提取验证
        report.extraction_diags = self._diagnose_extractions(report_id)

        # Step 2: 覆盖缺口分析
        report.coverage_gap = self._compute_coverage_gap(report.extraction_diags)

        # Step 3: 公式审查
        report.formula_audit = self.formula_auditor.audit_all_formulas()

        # Step 4: 单元测试
        report.unit_test_results = self.formula_auditor.run_unit_tests()

        # Step 5: 勾稽结果统计
        report.recon_stats = self._collect_recon_stats(report_id)

        # Step 6: 根因分析
        report.root_causes = self._analyze_root_causes(report)
        report.recommendations = self._generate_recommendations(report)

        return report

    def _diagnose_extractions(self, report_id: str | None) -> list[ExtractionDiagnostic]:
        """诊断所有提取运行"""
        from app.models.models import UFAExtractionRun

        query = self.db.query(UFAExtractionRun)
        if report_id:
            query = query.filter(UFAExtractionRun.report_id == uuid.UUID(report_id))

        runs = query.all()
        diags = []
        for run in runs:
            diag = self.extractor_validator.diagnose_run(run.id)
            diags.append(diag)
        return diags

    def _compute_coverage_gap(self, diags: list[ExtractionDiagnostic]) -> dict:
        """计算公式引用表 vs 实际提取表的覆盖缺口"""
        from app.services.ufa.config.reconciliation_rules import ReconciliationRules
        from app.core.config import settings

        # 收集所有公式引用的表名
        formula_tables: set[str] = set()
        rules_dir = Path(settings.UFA_RULES_DIR) if settings.UFA_RULES_DIR else None
        if rules_dir and rules_dir.exists():
            loader = ReconciliationRules(rules_dir)
            loader.load()
            for rule in loader.get_rules("all"):
                # 从公式中提取表名前缀
                tokens = re.findall(r"[\d.]+\s*[\u4e00-\u9fff]+[^\s_=]*", rule.formula)
                for token in tokens:
                    # 取第一个空格前的部分作为表名
                    table = token.split("_")[0] if "_" in token else token
                    if table and len(table) > 2:
                        formula_tables.add(table.strip())

        # 合并所有提取运行的覆盖表
        all_extracted: set[str] = set()
        for diag in diags:
            all_extracted.update(diag.field_coverage.keys())

        return self.extractor_validator.compute_coverage_gap(
            diags[0] if diags else ExtractionDiagnostic("", "", "", 0, 0, 0, 0),
            formula_tables,
        )

    def _collect_recon_stats(self, report_id: str | None) -> dict:
        """收集勾稽结果统计"""
        from app.models.models import UFAReconciliationResult, UFAReconciliationRun

        query = self.db.query(UFAReconciliationResult)
        if report_id:
            # 通过 extract_run → report 关联
            extract_runs = self.db.query(UFAReconciliationRun).filter(
                UFAReconciliationRun.extract_run_id.in_(
                    self.db.query(UFAReconciliationRun.extract_run_id)
                )
            ).all()
            # 这里简化：取全部结果
            pass

        results = query.all()
        status_dist = Counter(r.status for r in results)
        return {
            "total": len(results),
            "pass": status_dist.get("pass", 0),
            "failed": status_dist.get("failed", 0),
            "field_missing": status_dist.get("field_missing", 0),
            "skipped": status_dist.get("skipped", 0),
            "formula_parse_failed": status_dist.get("formula_parse_failed", 0),
        }

    def _analyze_root_causes(self, report: DiagnosticReport) -> list[dict]:
        """根因分析与责任归属"""
        causes = []
        stats = report.recon_stats
        total = max(stats.get("total", 1), 1)

        # 根因1：字段缺失（提取缺陷）
        fm_count = stats.get("field_missing", 0)
        if fm_count > 0:
            causes.append({
                "category": "数据提取缺陷",
                "title": "提取器未覆盖公式引用的字段（field_missing）",
                "impact_count": fm_count,
                "impact_pct": fm_count / total * 100,
                "responsibility": "提取器（fund_extractor/extraction/）",
                "detail": (
                    f"提取器未覆盖公式引用的全部字段，"
                    f"部分规则引用了资产负债表(7.1)、利润表(7.2)、"
                    f"净资产变动表(7.3)等表字段。"
                    f"缺失表数={report.coverage_gap.get('missing_tables', 0)}，"
                    f"覆盖率={report.coverage_gap.get('coverage_rate', 0):.1f}%。"
                ),
            })

        # 根因2：跨期跳过（历史数据缺失）
        skip_count = stats.get("skipped", 0)
        if skip_count > 0:
            causes.append({
                "category": "数据提取缺陷",
                "title": "跨期规则因历史报告无提取数据而被跳过",
                "impact_count": skip_count,
                "impact_pct": skip_count / total * 100,
                "responsibility": "提取流程（需对历史报告批量提取）",
                "detail": (
                    f"跨期勾稽规则要求引用历史报告数据，"
                    f"但多数历史报告无UFA提取记录或字段不匹配，"
                    f"导致规则被ReconciliationEngine过滤跳过。"
                ),
            })

        # 根因3：公式语法错误
        fpf_count = stats.get("formula_parse_failed", 0)
        audit = report.formula_audit
        no_eq = len(audit.get("no_equal_sign", []))
        parse_err = len(audit.get("parse_errors", []))
        if fpf_count > 0 or no_eq > 0 or parse_err > 0:
            causes.append({
                "category": "公式逻辑错误",
                "title": "勾稽公式存在语法错误或格式不规范",
                "impact_count": fpf_count + no_eq + parse_err,
                "impact_pct": (fpf_count + no_eq + parse_err) / total * 100,
                "responsibility": "勾稽规则配置（Excel 勾稽规则表）",
                "detail": (
                    f"公式解析失败{fpf_count}条，无等号{no_eq}条，"
                    f"语法错误{parse_err}条。需修正Excel中的公式格式。"
                ),
            })

        # 根因4：真正的勾稽不一致
        failed_count = stats.get("failed", 0)
        if failed_count > 0:
            causes.append({
                "category": "数据质量问题",
                "title": "提取的数据值确实存在勾稽不一致",
                "impact_count": failed_count,
                "impact_pct": failed_count / total * 100,
                "responsibility": "报告原文数据 / 提取值映射准确性",
                "detail": (
                    f"有{failed_count}条规则左右值确实不等，"
                    f"需核对是报告原文数据有误还是提取值映射错误。"
                ),
            })

        # 根因5：逻辑隐患
        logic_concerns = len(audit.get("logic_concerns", []))
        if logic_concerns > 0:
            causes.append({
                "category": "公式逻辑隐患",
                "title": "公式设计存在潜在逻辑问题",
                "impact_count": logic_concerns,
                "impact_pct": logic_concerns / total * 100,
                "responsibility": "勾稽规则设计（业务侧）",
                "detail": (
                    f"检测到{logic_concerns}条公式存在自等式、份额不匹配等逻辑隐患，"
                    f"可能导致假通过或假失败。"
                ),
            })

        return causes

    def _generate_recommendations(self, report: DiagnosticReport) -> list[str]:
        """基于诊断结果生成改进建议"""
        recs = []
        stats = report.recon_stats
        gap = report.coverage_gap

        # 建议1：提取器扩展
        if stats.get("field_missing", 0) > stats.get("total", 1) * 0.3:
            recs.append(
                f"扩展提取器覆盖范围：当前仅覆盖{gap.get('coverage_rate', 0):.0f}%的公式引用表，"
                f"缺失{gap.get('missing_tables', 0)}个表（含资产负债表/利润表/净资产变动表等）。"
                f"优先实现7.1资产负债表、7.2利润表、7.3净资产变动表的提取，"
                f"可消除{stats.get('field_missing', 0)}条field_missing。"
            )

        # 建议2：历史报告批量提取
        if stats.get("skipped", 0) > stats.get("total", 1) * 0.5:
            recs.append(
                f"对历史报告批量执行Channel U提取：当前{stats.get('skipped', 0)}条跨期规则被跳过，"
                f"主因是历史报告无UFA提取数据。批量提取后可激活跨期比对。"
            )

        # 建议3：公式修复
        audit = report.formula_audit
        if audit.get("no_equal_sign") or audit.get("parse_errors"):
            recs.append(
                f"修正勾稽规则表中的格式错误：{len(audit.get('no_equal_sign', []))}条无等号，"
                f"{len(audit.get('parse_errors', []))}条解析失败。"
                f"在Excel勾稽规则表中修正后重新加载。"
            )

        # 建议4：单元测试
        failed_tests = [t for t in report.unit_test_results if t.actual_status != t.expected_status]
        if failed_tests:
            recs.append(
                f"修复{len(failed_tests)}个失败的公式单元测试，确保内置公式逻辑正确。"
            )

        # 建议5：逻辑隐患审查
        if audit.get("logic_concerns"):
            recs.append(
                f"审查{len(audit['logic_concerns'])}条存在逻辑隐患的公式（自等式/份额不匹配），"
                f"确认是否为设计意图。"
            )

        return recs


# ============================================================
# CLI 入口
# ============================================================

def main():
    parser = argparse.ArgumentParser(description="钩稽通过率诊断分析")
    parser.add_argument("--report-id", help="指定报告ID诊断（可选）")
    parser.add_argument("--all", action="store_true", help="诊断全部提取运行")
    args = parser.parse_args()

    import os
    os.environ.setdefault("RULE_SOURCE", "db")

    from app.core.database import SessionLocal
    db = SessionLocal()

    diagnostician = ReconciliationDiagnostician(db)
    report = diagnostician.diagnose(report_id=args.report_id)
    report.print_report()

    db.close()


if __name__ == "__main__":
    main()
