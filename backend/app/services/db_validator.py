"""
数据库验证服务 — 数据类问题的严格验证

与 rules_engine.py 互补：
  - rules_engine.py: 基于 LLM 提取数据的纯逻辑/数值校验（无外部数据源）
  - db_validator.py: 将提取数据与数据库中的历史数据/基准值做严格比对

适用场景：
  - 跨期连续性验证（本期 vs 上期数据）
  - 基准值偏差检测（实际值 vs 数据库中存储的基准值/阈值）
  - 同基金不同版本对比
  - 数据完整性交叉验证
"""

import logging
from datetime import datetime
from typing import Any

from ..core.database import SessionLocal
from ..models.models import Report, Fund, AuditIssue, Rule
from .rules_engine import IssueCandidate

logger = logging.getLogger(__name__)


class DBValidationResult:
    """数据库验证结果"""

    def __init__(self):
        self.issues: list[IssueCandidate] = []
        self.warnings: list[str] = []
        self.checked_fields: int = 0

    def add_issue(self, issue: IssueCandidate):
        self.issues.append(issue)

    def add_warning(self, warning: str):
        self.warnings.append(warning)

    def to_dict(self) -> dict:
        return {
            "issue_count": len(self.issues),
            "warning_count": len(self.warnings),
            "checked_fields": self.checked_fields,
            "issues": [i.model_dump() for i in self.issues],
            "warnings": self.warnings,
        }


class DBValidator:
    """
    数据库验证器

    将 LLM 提取的结构化数据与数据库中的历史/基准数据进行严格比对，
    发现跨期不一致、阈值偏差等规则引擎无法检出的问题。
    """

    def __init__(self, db=None):
        self.db = db or SessionLocal()

    def validate(self, report_id: str, extracted_data: dict) -> DBValidationResult:
        """
        执行完整的数据库验证

        Args:
            report_id: 当前报告 ID
            extracted_data: LLM 提取的结构化数据

        Returns:
            DBValidationResult
        """
        result = DBValidationResult()

        if not extracted_data:
            result.add_warning("无提取数据，跳过数据库验证")
            return result

        report = self.db.query(Report).filter(Report.id == report_id).first()
        if not report:
            result.add_warning(f"报告不存在: {report_id}")
            return result

        # 1. 跨期连续性验证
        self._validate_cross_period(report, extracted_data, result)

        # 2. 基准值偏差检测
        self._validate_thresholds(report, extracted_data, result)

        # 3. 数据完整性验证
        self._validate_completeness(report, extracted_data, result)

        logger.info(
            f"DB验证完成: report_id={report_id}, "
            f"checked={result.checked_fields}, issues={len(result.issues)}"
        )
        return result

    def _validate_cross_period(
        self, report: Report, extracted_data: dict, result: DBValidationResult
    ):
        """跨期连续性验证：本期数据 vs 上一期数据"""
        # 查找同基金上一期报告
        prev_report = self._find_previous_report(report)
        if not prev_report or not prev_report.parsed_structure:
            result.add_warning("无上一期报告数据，跳过跨期验证")
            return

        prev_extracted = prev_report.parsed_structure.get("extracted_data", {})
        if not prev_extracted:
            result.add_warning("上一期报告无提取数据，跳过跨期验证")
            return

        # 份额连续性验证
        self._check_shares_continuity(extracted_data, prev_extracted, result)

        # 净值连续性验证
        self._check_nav_continuity(extracted_data, prev_extracted, result)

        # 财务指标跨期（G-051 / CY-007 类）
        self._check_nav_end_continuity(extracted_data, prev_extracted, result)

    def _validate_thresholds(
        self, report: Report, extracted_data: dict, result: DBValidationResult
    ):
        """基准值/阈值偏差检测"""
        report_info = extracted_data.get("report_info", {})
        fund_type = self._infer_fund_type(report_info)

        # 前十大持仓集中度阈值
        top10_data = extracted_data.get("top10_stocks", [])
        if top10_data:
            total_ratio = 0.0
            for stock in top10_data:
                ratio = _parse_float(stock.get("nav_ratio"))
                if ratio is not None:
                    total_ratio += ratio

            result.checked_fields += 1

            # 根据基金类型设定不同阈值
            thresholds = {
                "equity": 80.0,   # 主动权益类前十集中度通常 < 80%
                "index": 99.0,    # 指数基金前十集中度可能很高
                "bond": 40.0,     # 债券型通常较低
                "money_market": 20.0,  # 货基更低
                "qdii": 80.0,
            }
            threshold = thresholds.get(fund_type, 80.0)

            if total_ratio > threshold:
                result.add_issue(IssueCandidate(
                    rule_code="DB-THRESHOLD-001",
                    severity="warning",
                    section_id="sec5.3.1",
                    title=f"前十大持仓集中度超过阈值",
                    description=f"前十大重仓股占净值比合计 {total_ratio:.2f}%，超过 {fund_type} 类基金阈值 {threshold}%",
                ))

        # 费率合理性检查
        financial = extracted_data.get("financial_indicators", {})
        if financial:
            result.checked_fields += 1
            # 可扩展：与数据库中同类型基金费率均值比较

    def _validate_completeness(
        self, report: Report, extracted_data: dict, result: DBValidationResult
    ):
        """数据完整性验证：检查提取数据与报告结构的交叉一致性"""
        report_info = extracted_data.get("report_info", {})
        report_type = report_info.get("report_type", report.report_type)

        # 季报应有份额变动数据
        if report_type in ("q1", "q2", "q3", "q4"):
            share_changes = extracted_data.get("share_changes")
            if not share_changes:
                result.checked_fields += 1
                result.add_issue(IssueCandidate(
                    rule_code="DB-COMPLETE-001",
                    severity="info",
                    section_id="sec6",
                    title="季报缺少份额变动数据",
                    description=f"报告类型为{report_type}，但未提取到份额变动数据",
                ))

        # 年报/半年报应有完整财务指标
        if report_type in ("annual", "semi"):
            financial = extracted_data.get("financial_indicators")
            if not financial:
                result.checked_fields += 1
                result.add_issue(IssueCandidate(
                    rule_code="DB-COMPLETE-002",
                    severity="warning",
                    section_id="sec3.1",
                    title="年报/半年报缺少财务指标数据",
                    description=f"报告类型为{report_type}，但未提取到主要财务指标数据",
                ))

    def _check_shares_continuity(
        self,
        current: dict,
        previous: dict,
        result: DBValidationResult,
    ):
        """份额跨期连续性：本期期初 ≈ 上期期末"""
        curr_shares = current.get("share_changes", {})
        prev_shares = previous.get("share_changes", {})

        for class_key in ["class_a", "class_c"]:
            curr = curr_shares.get(class_key, {})
            prev = prev_shares.get(class_key, {})
            if not curr or not prev:
                continue

            curr_opening = _parse_float(curr.get("opening_shares"))
            prev_closing = _parse_float(prev.get("closing_shares"))

            if curr_opening is not None and prev_closing is not None:
                result.checked_fields += 1
                diff_pct = abs(curr_opening - prev_closing) / max(abs(prev_closing), 1) * 100

                # CY-001 / G-043: 跨期应完全一致（P1）
                if curr_opening != prev_closing:
                    abs_diff = abs(curr_opening - prev_closing)
                    severity = "danger" if diff_pct > 0.01 else "warning"
                    result.add_issue(IssueCandidate(
                        rule_code="CY-001",
                        severity=severity,
                        section_id="sec6",
                        title=f"份额跨期不一致（{class_key}）",
                        description=(
                            f"本期期初份额 {curr_opening:,.2f} 与上期期末份额 "
                            f"{prev_closing:,.2f} 差异 {abs_diff:,.2f}（{diff_pct:.4f}%）"
                        ),
                    ))

    def _check_nav_continuity(
        self,
        current: dict,
        previous: dict,
        result: DBValidationResult,
    ):
        """净值跨期连续性：本期期初净值 ≈ 上期期末净值"""
        curr_nav = current.get("nav_performance", {})
        prev_nav = previous.get("nav_performance", {})

        if not curr_nav or not prev_nav:
            return

        # 对于货币基金，净值始终为1，跳过此检查
        report_info = current.get("report_info", {})
        fund_name = str(report_info.get("fund_name", ""))
        if "货币" in fund_name or "现金" in fund_name:
            return

        for class_key in ["class_a", "class_c"]:
            curr_opening_nav = _parse_float(
                curr_nav.get(class_key, {}).get("opening_nav")
            )
            prev_closing_nav = _parse_float(
                prev_nav.get(class_key, {}).get("closing_nav")
            )

            if curr_opening_nav is not None and prev_closing_nav is not None:
                result.checked_fields += 1
                diff_pct = abs(curr_opening_nav - prev_closing_nav) / max(abs(prev_closing_nav), 0.01) * 100

                if diff_pct > 10.0:
                    result.add_issue(IssueCandidate(
                        rule_code="DB-CROSS-003",
                        severity="danger",
                        section_id="sec3.2",
                        title=f"净值跨期偏差过大（{class_key}）",
                        description=(
                            f"本期期初净值 {curr_opening_nav:.4f} 与上期期末净值 "
                            f"{prev_closing_nav:.4f} 偏差 {diff_pct:.2f}%"
                        ),
                    ))

    def _check_nav_end_continuity(
        self,
        current: dict,
        previous: dict,
        result: DBValidationResult,
    ):
        """CY-002: 期末净值跨期守卫（防提取列错位）。

        财务指标只有期末净值（nav_end），期初不可得；「本期期初 = 上期期末」
        的衔接断言由 UFA 跨期勾稽承接（6.3 本期期初 vs 6.1 上年度末），
        此处不重复。期末 vs 期末逐期必然变动（盈亏、申赎），旧实现按 0.01%
        阈值比对等同于「但凡有盈亏即误报」，已移除。

        仅保留一个精确守卫：两期期末净值分毫不差在实务中几乎不可能，
        出现即高度疑似本期列错抄上期列的提取错误。
        """
        curr_fi = current.get("financial_indicators", {})
        prev_fi = previous.get("financial_indicators", {})
        for ck in ["class_a", "class_c", "total"]:
            curr = curr_fi.get(ck, {}) if isinstance(curr_fi.get(ck), dict) else {}
            prev = prev_fi.get(ck, {}) if isinstance(prev_fi.get(ck), dict) else {}
            curr_nav = _parse_float(curr.get("nav_end"))
            prev_nav = _parse_float(prev.get("nav_end"))
            if curr_nav is not None and prev_nav is not None:
                result.checked_fields += 1
                if curr_nav == prev_nav and curr_nav != 0:
                    result.add_issue(IssueCandidate(
                        rule_code="CY-002",
                        severity="warning",
                        section_id="sec3",
                        title=f"期末净值与上期完全相同（{ck}），疑似提取列错位",
                        description=(
                            f"本期期末净值 {curr_nav:,.2f} 与上期期末净值分毫不差，"
                            "两期期末值在实务中几乎不可能相同，"
                            "疑似本期列错抄上期列，请核对财务指标提取"
                        ),
                    ))

    def _find_previous_report(self, report: Report) -> Report | None:
        """查找同基金的上一期报告"""
        return (
            self.db.query(Report)
            .filter(
                Report.fund_id == report.fund_id,
                Report.period_end < report.period_end,
                Report.id != report.id,
            )
            .order_by(Report.period_end.desc())
            .first()
        )

    def _infer_fund_type(self, report_info: dict) -> str:
        """从报告信息推断基金类型"""
        fund_name = str(report_info.get("fund_name", "") or report_info.get("fund_short_name", ""))
        if "货币" in fund_name or "现金" in fund_name:
            return "money_market"
        if "ETF" in fund_name.upper() or "指数" in fund_name:
            return "index"
        if "债券" in fund_name or "纯债" in fund_name:
            return "bond"
        if "QDII" in fund_name:
            return "qdii"
        return "equity"

    def close(self):
        if self.db:
            self.db.close()


def _parse_float(value: Any) -> float | None:
    """安全解析浮点数"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip().replace(",", "").replace("，", "").replace("%", "")
    if s in ("-", "—", "N/A", "null", "None", ""):
        return None
    try:
        return float(s)
    except ValueError:
        return None


def run_db_validation(report_id: str, extracted_data: dict) -> DBValidationResult:
    """便捷函数：执行数据库验证"""
    validator = DBValidator()
    try:
        return validator.validate(report_id, extracted_data)
    finally:
        validator.close()
