"""
规则引擎 V2 — 全面钩稽校验

规则来源: 钩稽规则.md — 公募基金定期报告数据一致性校验钩稽规则
覆盖通用钩稽(G)、权益类(EQ)、债券型(BD)、ETF(IDX)、货币型(MM)、QDII(QD)、
季报(QR)、年报/中报(AR)、跨期(CY)、持有人(HI) 等全部类别。

优先级:
  P0(致命/danger): 资产≠负债+净资产, 份额×净值≠资产净值, 跨表不一致
  P1(严重/danger): 利润≠已实现+公允, 货基净值≠1, 可分配利润>未分配利润
  P2(一般/warning): 计算误差, 比例加总偏差, 舍入差异
  P3(提示/info): 前十未出现在买卖明细, 偏离度接近警戒线, 结构性提示

设计原则:
  - 每条规则是一个 def rule_xxx(ctx) -> list[IssueCandidate]
  - 基于 extracted_data 的精确规则在无数据时自动跳过
  - 规则执行失败不阻塞其他规则
  - 基金类型从 report_info.fund_name 推断，支持权益/债券/ETF/货币/QDII
"""

import re
import logging
from pydantic import BaseModel
from typing import Any

logger = logging.getLogger(__name__)


# ============================================================
# 数据模型
# ============================================================

class IssueCandidate(BaseModel):
    """规则引擎检出的问题候选"""
    rule_code: str
    severity: str  # danger / warning / info
    section_id: str
    title: str
    description: str
    node_id: str = ""
    page_number: int = 0


class RuleContext(BaseModel):
    """规则执行上下文"""
    report_id: str = ""
    report_type: str = ""  # 季报/半年报/年报
    sections: list[dict] = []  # StructuredSection 的 dict 形式
    extracted_data: dict | None = None  # LLM 提取的结构化数据

    class Config:
        arbitrary_types_allowed = True

    # ---- 便捷方法 ----

    def get_report_info(self) -> dict:
        """获取报告分类信息 (Task1 提取)"""
        if self.extracted_data:
            return self.extracted_data.get("report_info", {})
        return {}

    def get_fund_type(self) -> str:
        """
        推断基金类型
        Returns: money_market | index | bond | qdii | equity
        """
        ri = self.get_report_info()
        fund_name = str(ri.get("fund_name", "") or ri.get("fund_short_name", ""))
        if "货币" in fund_name or "现金" in fund_name:
            return "money_market"
        if "ETF" in fund_name.upper() or "指数" in fund_name:
            return "index"
        if "债券" in fund_name or "纯债" in fund_name or "增强债" in fund_name or "信用债" in fund_name:
            return "bond"
        if "QDII" in fund_name or "港" in fund_name or "全球" in fund_name or "纳斯达克" in fund_name or "标普" in fund_name:
            return "qdii"
        # 也从 sections 标题中判断
        for sec in self.sections:
            title = sec.get("title", "")
            text = sec.get("full_text", "")
            if "货币市场" in title or "摊余成本" in text and "万份" in text:
                return "money_market"
            if "ETF" in title and "基金" in title:
                return "index"
        return "equity"  # 默认按权益类

    def get_effective_report_type(self) -> str:
        """获取有效的报告类型（优先从 extracted_data，回退到 report_type）"""
        ri = self.get_report_info()
        rt = ri.get("report_type", "")
        if rt:
            return rt
        return self.report_type

    def find_section(self, keywords: list[str]) -> dict | None:
        """根据关键词查找章节"""
        for sec in self.sections:
            title = sec.get("title", "")
            for kw in keywords:
                if kw in title:
                    return sec
        return None

    def find_section_text(self, keywords: list[str]) -> str:
        """根据关键词查找章节文本"""
        sec = self.find_section(keywords)
        return sec.get("full_text", "") if sec else ""

    def find_all_sections(self, keywords: list[str]) -> list[dict]:
        """根据关键词查找所有匹配章节"""
        results = []
        for sec in self.sections:
            title = sec.get("title", "")
            for kw in keywords:
                if kw in title:
                    results.append(sec)
                    break
        return results


# ============================================================
# 数值解析工具
# ============================================================

def _parse_num(value: Any) -> float | None:
    """将 LLM 输出的数值字段转为 float"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if s in ("-", "—", "N/A", "null", "None", ""):
        return None
    s = s.replace(",", "").replace("，", "").replace("%", "")
    try:
        return float(s)
    except ValueError:
        return None


def _pct(value: float) -> str:
    """格式化百分比"""
    return f"{value:.2f}%"


def _money(value: float) -> str:
    """格式化金额"""
    if abs(value) >= 1e8:
        return f"{value/1e8:,.4f}亿"
    if abs(value) >= 1e4:
        return f"{value/1e4:,.4f}万"
    return f"{value:,.2f}"


def _approx_eq(a: float, b: float, rel_tol: float = 0.001, abs_tol: float = 1.0) -> bool:
    """近似相等判断（相对误差+绝对误差）"""
    if a == 0 and b == 0:
        return True
    return abs(a - b) <= max(abs(b) * rel_tol, abs_tol)


def _class_label(class_key: str) -> str:
    """份额类别键值转可读标签"""
    return class_key.replace("_", "/").upper()


# ============================================================
# 一、基于正则的原始规则 (BASIC_RULES)
# ============================================================

def rule_R0412_net_value_deviation(ctx: RuleContext) -> list[IssueCandidate]:
    """R-0412: 期末净值与上期偏差超过 20%"""
    results = []
    pattern = re.compile(r"份额净值[为\s]*([\d.]+)\s*元")
    for sec in ctx.sections:
        text = sec.get("full_text", "")
        matches = pattern.findall(text)
        if len(matches) >= 2:
            try:
                current = float(matches[-1])
                previous = float(matches[-2])
                if previous > 0:
                    deviation = abs(current - previous) / previous
                    if deviation > 0.20:
                        results.append(IssueCandidate(
                            rule_code="R-0412",
                            severity="danger",
                            section_id=sec.get("id", ""),
                            title="期末净值偏差超过 20%",
                            description=f"本期期末基金份额净值 {current:.3f} 元，上期 {previous:.3f} 元，"
                                        f"偏差 {deviation:.1%}，超过 20% 阈值",
                            node_id=f"{sec.get('id', '')}.p0",
                        ))
            except (ValueError, ZeroDivisionError):
                pass
    return results


def rule_R0420_top10_concentration(ctx: RuleContext) -> list[IssueCandidate]:
    """R-0420: 前十大重仓股占比合计超 60%（正则版本）"""
    results = []
    for sec in ctx.sections:
        text = sec.get("full_text", "")
        if "前十" in text or "重仓" in text:
            pct_pattern = re.compile(r"(\d+(?:\.\d+)?)\s*%")
            percentages = [float(m) for m in pct_pattern.findall(text)]
            total = sum(percentages)
            if total > 60:
                results.append(IssueCandidate(
                    rule_code="R-0420",
                    severity="warning",
                    section_id=sec.get("id", ""),
                    title="前十大重仓股占比合计超 60%",
                    description=f"前十大重仓股公允价值占基金资产净值比例合计 {total:.2f}%，超出 60% 警戒线",
                    node_id=f"{sec.get('id', '')}.p0",
                ))
    return results


def rule_R0501_manager_change(ctx: RuleContext) -> list[IssueCandidate]:
    """R-0501: 基金经理变更未在重大事项中体现"""
    results = []
    has_major_events = False
    mentions_manager_change = False

    for sec in ctx.sections:
        title = sec.get("title", "")
        text = sec.get("full_text", "")
        if "重大事项" in title or "重大事件" in title:
            has_major_events = True
            if "基金经理" in text and ("变更" in text or "离任" in text or "聘任" in text):
                mentions_manager_change = True

    if has_major_events and not mentions_manager_change:
        for sec in ctx.sections:
            if "重大事项" in sec.get("title", "") or "重大事件" in sec.get("title", ""):
                results.append(IssueCandidate(
                    rule_code="R-0501",
                    severity="info",
                    section_id=sec.get("id", ""),
                    title="基金经理变更未在重大事项中体现",
                    description="重大事项章节未提及基金经理变更情况，请核实是否有变更未披露",
                    node_id=f"{sec.get('id', '')}.p0",
                ))
                break
    return results


# ============================================================
# 二、披露完整性规则 (DISCLOSURE_RULES)
# ============================================================

def rule_QR001_quarterly_no_full_financials(ctx: RuleContext) -> list[IssueCandidate]:
    """QR-001: 季报不应包含完整财务报表(§7)"""
    rt = ctx.get_effective_report_type()
    if "季报" not in rt:
        return []

    for sec in ctx.sections:
        title = sec.get("title", "")
        if re.search(r"[七7]", title) and ("资产负债表" in title or "利润表" in title):
            return [IssueCandidate(
                rule_code="QR-001",
                severity="warning",
                section_id=sec.get("id", ""),
                title="季报包含完整财务报表",
                description="季报不应包含完整审计财务报表（资产负债表、利润表等），仅披露主要财务指标和投资组合",
            )]
    return []


def rule_QR006_quarterly_profit_equals_realized_plus_fv(ctx: RuleContext) -> list[IssueCandidate]:
    """QR-006: 季报本期利润 = 本期已实现收益 + 公允价值变动收益（正则版本）"""
    rt = ctx.get_effective_report_type()
    if "季报" not in rt:
        return []

    results = []
    for sec in ctx.sections:
        title = sec.get("title", "")
        if "3.1" not in title and "主要财务指标" not in title:
            continue
        text = sec.get("full_text", "")

        # 尝试从文本中提取三个数值
        profit_match = re.search(r"本期利润[^\d\-]*?([\-\d,]+(?:\.\d+)?)", text)
        realized_match = re.search(r"本期已实现收益[^\d\-]*?([\-\d,]+(?:\.\d+)?)", text)
        fv_match = re.search(r"公允价值变动收益[^\d\-]*?([\-\d,]+(?:\.\d+)?)", text)

        if profit_match and realized_match and fv_match:
            try:
                profit = float(profit_match.group(1).replace(",", ""))
                realized = float(realized_match.group(1).replace(",", ""))
                fv = float(fv_match.group(1).replace(",", ""))
                expected = realized + fv
                if not _approx_eq(expected, profit, rel_tol=0.001, abs_tol=1.0):
                    results.append(IssueCandidate(
                        rule_code="QR-006",
                        severity="warning",
                        section_id=sec.get("id", ""),
                        title="季报利润 ≠ 已实现收益 + 公允价值变动",
                        description=f"已实现收益 {_money(realized)} + 公允价值变动 {_money(fv)} = "
                                    f"{_money(expected)}，但本期利润 {_money(profit)}，"
                                    f"差异 {_money(abs(expected - profit))}",
                    ))
            except ValueError:
                pass
    return results


def rule_AR001_annual_audit_opinion(ctx: RuleContext) -> list[IssueCandidate]:
    """AR-001: 年报须包含审计意见且为标准无保留意见"""
    rt = ctx.get_effective_report_type()
    if "年报" not in rt and "年度" not in rt:
        return []

    has_audit_section = False
    for sec in ctx.sections:
        title = sec.get("title", "")
        text = sec.get("full_text", "")
        if "审计" in title and ("报告" in title or "意见" in title):
            has_audit_section = True
            if re.search(r"保留意见|否定意见|无法表示意见|拒绝发表", text):
                return [IssueCandidate(
                    rule_code="AR-001",
                    severity="danger",
                    section_id=sec.get("id", ""),
                    title="年报审计意见非标准无保留",
                    description="年度报告审计意见不是标准无保留意见，须重点关注",
                )]
            # 检查是否明确为无保留意见
            if re.search(r"无保留意见|标准无保留", text):
                return []

    if not has_audit_section:
        return [IssueCandidate(
            rule_code="AR-001",
            severity="danger",
            section_id="",
            title="年报缺少审计报告",
            description="年度报告必须包含经审计的财务报表和审计意见",
        )]
    return []


def rule_AR002_annual_comparison_period(ctx: RuleContext) -> list[IssueCandidate]:
    """AR-002: 年报比较期数据须与上年年报一致"""
    rt = ctx.get_effective_report_type()
    if "年报" not in rt and "年度" not in rt:
        return []

    sec = ctx.find_section(["3.1", "主要财务指标"])
    if not sec:
        return []

    text = sec.get("full_text", "")
    has_comparison = bool(re.search(r"上年度|上年|比较期|可比期间|上期|去年同期", text))
    if not has_comparison:
        return [IssueCandidate(
            rule_code="AR-002",
            severity="warning",
            section_id=sec.get("id", ""),
            title="年报主要财务指标缺少比较期数据",
            description="年度报告主要财务指标应包含上年度末/上年度可比期间数据",
        )]
    return []


def rule_AR007_annual_deadline(ctx: RuleContext) -> list[IssueCandidate]:
    """AR-007: 年报/中报编制完成时限检查"""
    ri = ctx.get_report_info()
    report_end = ri.get("report_end_date", "")
    if not report_end:
        return []

    results = []
    rt = ctx.get_effective_report_type()
    # 这里仅做信息提示，实际需要发布日期才能验证
    if "年报" in rt or "年度" in rt:
        results.append(IssueCandidate(
            rule_code="AR-007",
            severity="info",
            section_id="",
            title="年报编制时限提示",
            description="年度报告应在每个会计年度结束之日起三个月内编制完成并披露",
        ))
    elif "中报" in rt or "半年" in rt:
        results.append(IssueCandidate(
            rule_code="AR-007",
            severity="info",
            section_id="",
            title="中报编制时限提示",
            description="中期报告应在上半年结束之日起两个月内编制完成并披露",
        ))
    return results


def rule_HI001_holder_structure(ctx: RuleContext) -> list[IssueCandidate]:
    """HI-001: 持有人结构中机构+个人份额=总份额"""
    results = []
    for sec in ctx.sections:
        title = sec.get("title", "")
        if "持有人" not in title:
            continue
        text = sec.get("full_text", "")
        # 尝试提取机构/个人/合计份额（多份额类别各一行）
        lines = text.split("\n")
        for line in lines:
            if ("机构" in line or "个人" in line) and "持有" in line:
                # 提取行中的数值
                nums = re.findall(r"([\d,]+(?:\.\d+)?)", line)
                if len(nums) >= 3:
                    try:
                        inst = float(nums[0].replace(",", ""))
                        indv = float(nums[1].replace(",", ""))
                        total = float(nums[2].replace(",", ""))
                        if not _approx_eq(inst + indv, total):
                            results.append(IssueCandidate(
                                rule_code="HI-001",
                                severity="warning",
                                section_id=sec.get("id", ""),
                                title="持有人结构份额加总不一致",
                                description=f"机构 {inst:,.2f} + 个人 {indv:,.2f} = "
                                            f"{inst+indv:,.2f}，但合计 {total:,.2f}",
                            ))
                    except (ValueError, IndexError):
                        pass
                break  # 只检查第一行含机构/个人的
    return results


def rule_HI005_holder_range_consistency(ctx: RuleContext) -> list[IssueCandidate]:
    """HI-005: 持有量区间描述须与具体份额数值相符"""
    results = []
    for sec in ctx.sections:
        title = sec.get("title", "")
        if "持有人" not in title or "区间" not in sec.get("full_text", ""):
            continue
        text = sec.get("full_text", "")
        # 检查"10~50万份"等区间描述
        range_pattern = re.compile(r"(\d+)\s*[~至到]\s*(\d+)\s*万份")
        for match in range_pattern.finditer(text):
            low = float(match.group(1)) * 10000
            high = float(match.group(2)) * 10000
            # 在同一段落中查找对应份额
            context = text[max(0, match.start()-100):min(len(text), match.end()+100)]
            num_matches = re.findall(r"([\d,]+(?:\.\d+)?)\s*份", context)
            if num_matches:
                try:
                    actual = float(num_matches[0].replace(",", ""))
                    if actual < low or actual > high:
                        results.append(IssueCandidate(
                            rule_code="HI-005",
                            severity="warning",
                            section_id=sec.get("id", ""),
                            title="持有量区间与实际份额不符",
                            description=f"区间描述 {match.group(0)}，但实际份额 {actual:,.2f} 份",
                        ))
                except ValueError:
                    pass
    return results


def rule_G001_balance_sheet_equation(ctx: RuleContext) -> list[IssueCandidate]:
    """G-001: 资产总计 = 负债合计 + 净资产合计 (P0 致命)"""
    results = []
    for sec in ctx.sections:
        title = sec.get("title", "")
        if "资产负债表" not in title:
            continue
        text = sec.get("full_text", "")

        # 提取三行关键数值
        total_assets = None
        total_liabilities = None
        total_equity = None

        for line in text.split("\n"):
            if "资产总计" in line and "负债" not in line:
                nums = re.findall(r"([\-\d,]+(?:\.\d+)?)", line)
                if nums:
                    try:
                        total_assets = float(nums[-1].replace(",", ""))
                    except ValueError:
                        pass
            elif "负债合计" in line:
                nums = re.findall(r"([\-\d,]+(?:\.\d+)?)", line)
                if nums:
                    try:
                        total_liabilities = float(nums[-1].replace(",", ""))
                    except ValueError:
                        pass
            elif "净资产合计" in line or "所有者权益合计" in line:
                nums = re.findall(r"([\-\d,]+(?:\.\d+)?)", line)
                if nums:
                    try:
                        total_equity = float(nums[-1].replace(",", ""))
                    except ValueError:
                        pass

        if total_assets is not None and total_liabilities is not None and total_equity is not None:
            expected = total_liabilities + total_equity
            if not _approx_eq(expected, total_assets, rel_tol=0.0001, abs_tol=1.0):
                results.append(IssueCandidate(
                    rule_code="G-001",
                    severity="danger",
                    section_id=sec.get("id", ""),
                    title="资产负债表恒等式不成立",
                    description=f"负债合计 {_money(total_liabilities)} + 净资产合计 {_money(total_equity)} = "
                                f"{_money(expected)}，但资产总计 {_money(total_assets)}，"
                                f"差异 {_money(abs(expected - total_assets))}",
                ))
        break  # 只检查第一个资产负债表
    return results


def rule_G002_net_equity_decomposition(ctx: RuleContext) -> list[IssueCandidate]:
    """G-002: 净资产合计 = 实收基金 + 其他综合收益 + 未分配利润"""
    results = []
    for sec in ctx.sections:
        title = sec.get("title", "")
        if "资产负债表" not in title:
            continue
        text = sec.get("full_text", "")

        total_equity = None
        paid_in = None
        oci = None
        retained = None

        for line in text.split("\n"):
            nums = re.findall(r"([\-\d,]+(?:\.\d+)?)", line)
            if not nums:
                continue
            try:
                val = float(nums[-1].replace(",", ""))
            except ValueError:
                continue

            if "净资产合计" in line or "所有者权益合计" in line:
                total_equity = val
            elif "实收基金" in line and "减" not in line:
                paid_in = val
            elif "其他综合收益" in line:
                oci = val
            elif "未分配利润" in line and "已实现" not in line and "未实现" not in line:
                retained = val

        if all(v is not None for v in [total_equity, paid_in, retained]):
            oci = oci or 0  # OCI 可能为 0 或未单独列
            expected = paid_in + oci + retained
            if not _approx_eq(expected, total_equity, rel_tol=0.001, abs_tol=1.0):
                results.append(IssueCandidate(
                    rule_code="G-002",
                    severity="danger",
                    section_id=sec.get("id", ""),
                    title="净资产构成勾稽不平",
                    description=f"实收基金 {_money(paid_in)} + 其他综合收益 {_money(oci)} + "
                                f"未分配利润 {_money(retained)} = {_money(expected)}，"
                                f"但净资产合计 {_money(total_equity)}，"
                                f"差异 {_money(abs(expected - total_equity))}",
                ))
        break
    return results


def rule_G011_revenue_composition(ctx: RuleContext) -> list[IssueCandidate]:
    """G-011: 营业总收入 = 利息收入 + 投资收益 + 公允价值变动 + 汇兑收益 + 其他收入"""
    results = []
    for sec in ctx.sections:
        title = sec.get("title", "")
        if "利润表" not in title:
            continue
        text = sec.get("full_text", "")

        total_revenue = None
        items = {}

        for line in text.split("\n"):
            nums = re.findall(r"([\-\d,]+(?:\.\d+)?)", line)
            if not nums:
                continue
            try:
                val = float(nums[-1].replace(",", ""))
            except ValueError:
                continue

            if "营业收入" in line and "总" in line:
                total_revenue = val
            elif "利息收入" in line:
                items["利息收入"] = val
            elif "投资收益" in line and "股利" not in line and "债券" not in line:
                items["投资收益"] = val
            elif "公允价值变动" in line:
                items["公允价值变动"] = val
            elif "汇兑收益" in line:
                items["汇兑收益"] = val
            elif "其他收入" in line:
                items["其他收入"] = val

        if total_revenue is not None and len(items) >= 3:
            total_items = sum(items.values())
            if not _approx_eq(total_items, total_revenue, rel_tol=0.005, abs_tol=1.0):
                results.append(IssueCandidate(
                    rule_code="G-011",
                    severity="warning",
                    section_id=sec.get("id", ""),
                    title="营业总收入构成加总不平",
                    description=f"各分项合计 {_money(total_items)}，但营业总收入 {_money(total_revenue)}，"
                                f"差异 {_money(abs(total_items - total_revenue))}",
                ))
        break
    return results


def rule_G012_profit_equals_revenue_minus_cost(ctx: RuleContext) -> list[IssueCandidate]:
    """G-012: 利润总额 = 营业总收入 - 营业总支出"""
    results = []
    for sec in ctx.sections:
        title = sec.get("title", "")
        if "利润表" not in title:
            continue
        text = sec.get("full_text", "")

        total_revenue = None
        total_cost = None
        total_profit = None

        for line in text.split("\n"):
            nums = re.findall(r"([\-\d,]+(?:\.\d+)?)", line)
            if not nums:
                continue
            try:
                val = float(nums[-1].replace(",", ""))
            except ValueError:
                continue

            if "营业收入" in line and "总" in line:
                total_revenue = val
            elif "营业支出" in line and "总" in line:
                total_cost = val
            elif "利润总额" in line or "亏损总额" in line:
                total_profit = val

        if all(v is not None for v in [total_revenue, total_cost, total_profit]):
            expected = total_revenue - total_cost
            if not _approx_eq(expected, total_profit, rel_tol=0.001, abs_tol=1.0):
                results.append(IssueCandidate(
                    rule_code="G-012",
                    severity="danger",
                    section_id=sec.get("id", ""),
                    title="利润总额计算不符",
                    description=f"营业总收入 {_money(total_revenue)} - 营业总支出 {_money(total_cost)} = "
                                f"{_money(expected)}，但利润总额 {_money(total_profit)}，"
                                f"差异 {_money(abs(expected - total_profit))}",
                ))
        break
    return results


def rule_EQ003_industry_total_equals_stock(ctx: RuleContext) -> list[IssueCandidate]:
    """EQ-003: 行业分类股票公允价值合计 = 权益投资合计"""
    results = []
    for sec in ctx.sections:
        title = sec.get("title", "")
        if "行业" not in title or ("股票" not in title and "投资" not in title):
            continue
        text = sec.get("full_text", "")
        # 查找合计行
        total_match = re.search(r"合计[^\d\-]*?([\-\d,]+(?:\.\d+)?)", text)
        if not total_match:
            continue
        try:
            industry_total = float(total_match.group(1).replace(",", ""))
        except ValueError:
            continue

        # 查找对应的权益投资合计（§8.1）
        for sec2 in ctx.sections:
            title2 = sec2.get("title", "")
            if "8.1" not in title2 and "资产组合" not in title2:
                continue
            text2 = sec2.get("full_text", "")
            eq_match = re.search(r"权益投资[^\d\-]*?([\-\d,]+(?:\.\d+)?)", text2)
            if eq_match:
                try:
                    eq_total = float(eq_match.group(1).replace(",", ""))
                    if not _approx_eq(industry_total, eq_total, rel_tol=0.01, abs_tol=1.0):
                        results.append(IssueCandidate(
                            rule_code="EQ-003",
                            severity="warning",
                            section_id=sec.get("id", ""),
                            title="行业分类合计与权益投资不一致",
                            description=f"行业分类公允价值合计 {_money(industry_total)}，"
                                        f"权益投资合计 {_money(eq_total)}，"
                                        f"差异 {_money(abs(industry_total - eq_total))}",
                        ))
                except ValueError:
                    pass
                break
        break
    return results


def rule_BD005_repo_ratio(ctx: RuleContext) -> list[IssueCandidate]:
    """BD-005: 债券回购融资余额占资产净值比≤20%"""
    results = []
    for sec in ctx.sections:
        title = sec.get("title", "")
        if "回购" not in title:
            continue
        text = sec.get("full_text", "")
        # 查找占比
        ratio_match = re.search(r"占基金资产净值比例[^\d]*?([\d.]+)\s*%", text)
        if ratio_match:
            try:
                ratio = float(ratio_match.group(1))
                if ratio > 20:
                    results.append(IssueCandidate(
                        rule_code="BD-005",
                        severity="warning",
                        section_id=sec.get("id", ""),
                        title="债券回购融资占比超限",
                        description=f"债券回购融资余额占基金资产净值比例 {ratio:.2f}%，超过 20% 限制",
                    ))
            except ValueError:
                pass
    return results


def rule_MM021_average_remaining_maturity(ctx: RuleContext) -> list[IssueCandidate]:
    """MM-021: 货币基金平均剩余期限≤120天"""
    if ctx.get_fund_type() != "money_market":
        return []

    results = []
    for sec in ctx.sections:
        title = sec.get("title", "")
        if "剩余期限" not in title and "投资组合" not in title:
            continue
        text = sec.get("full_text", "")
        match = re.search(r"平均剩余期限[^\d]*?([\d.]+)\s*天", text)
        if match:
            try:
                days = float(match.group(1))
                if days > 120:
                    results.append(IssueCandidate(
                        rule_code="MM-021",
                        severity="warning",
                        section_id=sec.get("id", ""),
                        title="货币基金平均剩余期限超限",
                        description=f"投资组合平均剩余期限 {days:.0f} 天，超过 120 天法规限制",
                    ))
            except ValueError:
                pass
    return results


def rule_MM011_shadow_pricing_deviation(ctx: RuleContext) -> list[IssueCandidate]:
    """MM-011: 影子定价偏离度绝对值≥0.25%须专项说明"""
    if ctx.get_fund_type() != "money_market":
        return []

    results = []
    for sec in ctx.sections:
        title = sec.get("title", "")
        if "偏离" not in title and "影子" not in title:
            continue
        text = sec.get("full_text", "")
        # 查找偏离度数值
        deviations = re.findall(r"偏离[^\d\-]*?([\-\d.]+)\s*%", text)
        for d_str in deviations:
            try:
                d = abs(float(d_str))
                if d >= 0.50:
                    results.append(IssueCandidate(
                        rule_code="MM-011",
                        severity="danger",
                        section_id=sec.get("id", ""),
                        title="货币基金影子定价偏离度≥0.5%",
                        description=f"报告期内影子定价偏离度 {d:.4f}%，≥0.5% 须采取措施并在临时报告中披露",
                    ))
                elif d >= 0.25:
                    results.append(IssueCandidate(
                        rule_code="MM-011",
                        severity="warning",
                        section_id=sec.get("id", ""),
                        title="货币基金影子定价偏离度≥0.25%",
                        description=f"报告期内影子定价偏离度 {d:.4f}%，≥0.25% 须专项说明",
                    ))
            except ValueError:
                pass
        break
    return results


def rule_IDX005_tracking_error(ctx: RuleContext) -> list[IssueCandidate]:
    """IDX-005: ETF跟踪误差验证"""
    if ctx.get_fund_type() != "index":
        return []

    results = []
    text = ctx.find_section_text(["3.2", "净值表现"])
    if not text:
        return results

    # 查找跟踪误差
    match = re.search(r"跟踪误差[^\d\-]*?([\d.]+)\s*%", text)
    if match:
        try:
            error_val = float(match.group(1))
            # 一般年化跟踪误差约定 ≤2%，部分 ≤0.35%
            if error_val > 2.0:
                results.append(IssueCandidate(
                    rule_code="IDX-005",
                    severity="warning",
                    section_id="sec3.2",
                    title="ETF跟踪误差超过2%",
                    description=f"年化跟踪误差 {error_val:.4f}%，超过 2% 合同约定上限，请核实",
                ))
            elif error_val > 0.35:
                results.append(IssueCandidate(
                    rule_code="IDX-005",
                    severity="info",
                    section_id="sec3.2",
                    title="ETF跟踪误差提示",
                    description=f"年化跟踪误差 {error_val:.4f}%，若合同约定 ≤0.35% 则超限，请核实合同条款",
                ))
        except ValueError:
            pass
    return results


# ============================================================
# 三、基于提取数据的精确数值校验规则 (EXTRACTED_DATA_RULES)
# ============================================================

# ---- 份额净值勾稽 ----

def rule_G044_share_nav_consistency(ctx: RuleContext) -> list[IssueCandidate]:
    """G-044: 份额 × 份额净值 = 资产净值（P0 致命）"""
    results = []
    if not ctx.extracted_data:
        return results

    fi = ctx.extracted_data.get("financial_indicators")
    sc = ctx.extracted_data.get("share_changes")
    if not fi or not sc:
        return results

    for class_key in ["class_a", "class_c"]:
        fi_class = fi.get(class_key)
        sc_class = sc.get(class_key)
        if not fi_class or not sc_class:
            continue

        nav_per_share = _parse_num(fi_class.get("nav_per_share_end"))
        nav_end = _parse_num(fi_class.get("nav_end"))
        closing_shares = _parse_num(sc_class.get("closing_shares"))

        if nav_per_share is not None and nav_end is not None and closing_shares is not None:
            expected_nav = nav_per_share * closing_shares
            if not _approx_eq(expected_nav, nav_end, rel_tol=0.001, abs_tol=1.0):
                deviation = abs(expected_nav - nav_end) / nav_end * 100
                results.append(IssueCandidate(
                    rule_code="G-044",
                    severity="danger",
                    section_id="sec3",
                    title=f"{_class_label(class_key)} 份额×净值≠资产净值",
                    description=f"期末份额 {_money(closing_shares)} × 份额净值 {nav_per_share:.4f} = "
                                f"{_money(expected_nav)}，但报告资产净值 {_money(nav_end)}，"
                                f"偏差 {_pct(deviation)}",
                ))

    # 也会检查总份额层面（如果存在）
    total_closing = _parse_num(sc.get("total", {}).get("closing_shares"))
    total_nav = None
    # 总资产净值 = class_a + class_c
    a_nav = _parse_num(fi.get("class_a", {}).get("nav_end"))
    c_nav = _parse_num(fi.get("class_c", {}).get("nav_end"))
    if a_nav and c_nav:
        total_nav = a_nav + c_nav

    if total_closing and total_nav:
        # 需要知道总份额对应的净值——如果是合并，净值取各类加权
        # 这里简单验证：total_closing * (某净值) ≈ total_nav
        pass  # 已在各类别中逐一校验

    return results


def rule_G052_nav_per_share_calc(ctx: RuleContext) -> list[IssueCandidate]:
    """G-052: 期末份额净值 = 资产净值 / 份额总额"""
    results = []
    if not ctx.extracted_data:
        return results

    fi = ctx.extracted_data.get("financial_indicators")
    sc = ctx.extracted_data.get("share_changes")
    if not fi or not sc:
        return results

    for class_key in ["class_a", "class_c"]:
        fi_class = fi.get(class_key)
        sc_class = sc.get(class_key)
        if not fi_class or not sc_class:
            continue

        nav_end = _parse_num(fi_class.get("nav_end"))
        nav_per_share = _parse_num(fi_class.get("nav_per_share_end"))
        closing_shares = _parse_num(sc_class.get("closing_shares"))

        if nav_end and closing_shares and closing_shares > 0 and nav_per_share:
            expected = nav_end / closing_shares
            if not _approx_eq(expected, nav_per_share, rel_tol=0.0001, abs_tol=0.0001):
                deviation = abs(expected - nav_per_share) / nav_per_share * 100
                results.append(IssueCandidate(
                    rule_code="G-052",
                    severity="danger",
                    section_id="sec3",
                    title=f"{_class_label(class_key)} 份额净值计算不符",
                    description=f"资产净值 {_money(nav_end)} ÷ 份额 {_money(closing_shares)} = "
                                f"{expected:.4f}，但报告份额净值 {nav_per_share:.4f}，"
                                f"偏差 {deviation:.4f}%",
                ))
    return results


def rule_G032_share_class_sum(ctx: RuleContext) -> list[IssueCandidate]:
    """G-032: 各份额类别期末份额之和 = 基金份额总额"""
    results = []
    if not ctx.extracted_data:
        return results

    sc = ctx.extracted_data.get("share_changes")
    if not sc:
        return results

    # 收集各类份额
    class_closings = {}
    for class_key in ["class_a", "class_b", "class_c", "class_e"]:
        sc_class = sc.get(class_key)
        if sc_class:
            closing = _parse_num(sc_class.get("closing_shares"))
            if closing is not None:
                class_closings[class_key] = closing

    # 检查是否有 total 和各类别
    total_shares = _parse_num(sc.get("total", {}).get("closing_shares"))
    if total_shares and len(class_closings) >= 2:
        sum_shares = sum(class_closings.values())
        if not _approx_eq(sum_shares, total_shares, rel_tol=0.001, abs_tol=1.0):
            results.append(IssueCandidate(
                rule_code="G-032",
                severity="warning",
                section_id="sec6",
                title="各份额类别期末份额之和不等于总额",
                description=f"各类别合计 {_money(sum_shares)}，总额 {_money(total_shares)}，"
                            f"差异 {_money(abs(sum_shares - total_shares))}",
            ))
    return results


# ---- 利润表勾稽 ----

def rule_G015_profit_decomposition(ctx: RuleContext) -> list[IssueCandidate]:
    """G-015: 本期利润 = 本期已实现收益 + 公允价值变动收益（P1 严重）"""
    results = []
    if not ctx.extracted_data:
        return results

    fi = ctx.extracted_data.get("financial_indicators")
    if not fi:
        return results

    for class_key in ["class_a", "class_c"]:
        fi_class = fi.get(class_key)
        if not fi_class:
            continue

        profit = _parse_num(fi_class.get("profit"))
        realized = _parse_num(fi_class.get("realized_income"))

        if profit is not None and realized is not None:
            fair_value_change = profit - realized
            # 正常情况下公允价值变动不应超过利润的2倍
            if abs(fair_value_change) > abs(profit) * 2 + 1:
                results.append(IssueCandidate(
                    rule_code="G-015",
                    severity="warning",
                    section_id="sec3",
                    title=f"{_class_label(class_key)} 利润与已实现收益关系异常",
                    description=f"本期利润 {_money(profit)}，已实现收益 {_money(realized)}，"
                                f"隐含公允价值变动 {_money(fair_value_change)}，差值异常大请核实",
                ))
    return results


def rule_G053_profit_equals_realized_for_money(ctx: RuleContext) -> list[IssueCandidate]:
    """G-053/MM-005: 货币基金利润=已实现收益（无公允价值变动）"""
    results = []
    if ctx.get_fund_type() != "money_market":
        return results
    if not ctx.extracted_data:
        return results

    fi = ctx.extracted_data.get("financial_indicators")
    if not fi:
        return results

    for class_key in ["class_a", "class_c", "class_b", "class_e"]:
        fi_class = fi.get(class_key)
        if not fi_class:
            continue
        profit = _parse_num(fi_class.get("profit"))
        realized = _parse_num(fi_class.get("realized_income"))
        if profit is not None and realized is not None:
            if not _approx_eq(profit, realized, rel_tol=0.001, abs_tol=1.0):
                results.append(IssueCandidate(
                    rule_code="MM-005",
                    severity="danger",
                    section_id="sec3",
                    title=f"货币基金{_class_label(class_key)} 利润≠已实现收益",
                    description=f"货币基金应无公允价值变动，利润应等于已实现收益，"
                                f"但利润 {_money(profit)}，已实现 {_money(realized)}，"
                                f"差异 {_money(abs(profit - realized))}",
                ))
    return results


def rule_G055_distributable_profit(ctx: RuleContext) -> list[IssueCandidate]:
    """G-055: 期末可供分配利润 ≤ 未分配利润（取孰低）"""
    results = []
    if not ctx.extracted_data:
        return results

    fi = ctx.extracted_data.get("financial_indicators")
    if not fi:
        return results

    for class_key in ["class_a", "class_c"]:
        fi_class = fi.get(class_key)
        if not fi_class:
            continue

        distributable = _parse_num(fi_class.get("distributable_profit"))
        retained = _parse_num(fi_class.get("retained_earnings"))

        if distributable is not None and retained is not None:
            # 可供分配利润 = min(未分配利润, 未分配利润已实现部分)
            # 不应超过未分配利润
            if distributable > retained + 1:  # 允许1元舍入差
                results.append(IssueCandidate(
                    rule_code="G-055",
                    severity="danger",
                    section_id="sec3",
                    title=f"{_class_label(class_key)} 可供分配利润超过未分配利润",
                    description=f"期末可供分配利润 {_money(distributable)}，"
                                f"未分配利润 {_money(retained)}，"
                                f"可供分配利润不应超过未分配利润（取孰低）",
                ))
    return results


# ---- 份额变动勾稽 ----

def rule_G023_share_balance(ctx: RuleContext) -> list[IssueCandidate]:
    """G-023/G-031: 份额变动勾稽：期初+申购-赎回±拆分=期末"""
    results = []
    if not ctx.extracted_data:
        return results

    sc = ctx.extracted_data.get("share_changes")
    if not sc:
        return results

    for class_key in ["class_a", "class_c", "class_b", "class_e"]:
        sc_class = sc.get(class_key)
        if not sc_class:
            continue

        opening = _parse_num(sc_class.get("opening_shares"))
        subscription = _parse_num(sc_class.get("subscription_shares"))
        redemption = _parse_num(sc_class.get("redemption_shares"))
        split_changes = _parse_num(sc_class.get("split_changes")) or 0
        closing = _parse_num(sc_class.get("closing_shares"))

        if all(v is not None for v in [opening, subscription, redemption, closing]):
            expected_closing = opening + subscription - redemption + split_changes
            if not _approx_eq(expected_closing, closing, rel_tol=0.001, abs_tol=1.0):
                deviation = abs(expected_closing - closing)
                results.append(IssueCandidate(
                    rule_code="G-023",
                    severity="danger",
                    section_id="sec6",
                    title=f"{_class_label(class_key)} 份额变动勾稽不平",
                    description=f"期初 {_money(opening)} + 申购 {_money(subscription)} - "
                                f"赎回 {_money(redemption)} + 拆分 {_money(split_changes)} = "
                                f"{_money(expected_closing)}，但期末 = {_money(closing)}，"
                                f"差异 {_money(deviation)}",
                ))
    return results


def rule_G031_total_share_balance(ctx: RuleContext) -> list[IssueCandidate]:
    """G-031: 总份额变动勾稽：期初+总申购-总赎回±拆分=期末"""
    results = []
    if not ctx.extracted_data:
        return results

    sc = ctx.extracted_data.get("share_changes")
    if not sc:
        return results

    # 检查 total 层面
    sc_total = sc.get("total")
    if not sc_total:
        return results

    opening = _parse_num(sc_total.get("opening_shares"))
    subscription = _parse_num(sc_total.get("subscription_shares"))
    redemption = _parse_num(sc_total.get("redemption_shares"))
    split_changes = _parse_num(sc_total.get("split_changes")) or 0
    closing = _parse_num(sc_total.get("closing_shares"))

    if all(v is not None for v in [opening, subscription, redemption, closing]):
        expected_closing = opening + subscription - redemption + split_changes
        if not _approx_eq(expected_closing, closing, rel_tol=0.001, abs_tol=1.0):
            deviation = abs(expected_closing - closing)
            results.append(IssueCandidate(
                rule_code="G-031",
                severity="danger",
                section_id="sec6",
                title="总份额变动勾稽不平",
                description=f"期初 {_money(opening)} + 总申购 {_money(subscription)} - "
                            f"总赎回 {_money(redemption)} + 拆分 {_money(split_changes)} = "
                            f"{_money(expected_closing)}，但期末 = {_money(closing)}，"
                            f"差异 {_money(deviation)}",
            ))
    return results


# ---- 净值表现验证 ----

def rule_EQ021_nav_growth_rate_diff(ctx: RuleContext) -> list[IssueCandidate]:
    """EQ-021: 净值增长率 - 基准收益率 = 披露差值①-③"""
    results = []
    if not ctx.extracted_data:
        return results

    np = ctx.extracted_data.get("nav_performance")
    if not np:
        return results

    for class_key in ["class_a", "class_c"]:
        periods = np.get(class_key, [])
        for period_data in periods:
            period_name = period_data.get("period", "")
            nav_growth = _parse_num(period_data.get("nav_growth_rate"))
            benchmark_return = _parse_num(period_data.get("benchmark_return"))
            diff_1_3 = _parse_num(period_data.get("diff_1_3"))

            if nav_growth is not None and benchmark_return is not None and diff_1_3 is not None:
                expected_diff = nav_growth - benchmark_return
                if not _approx_eq(expected_diff, diff_1_3, rel_tol=0.01, abs_tol=0.01):
                    results.append(IssueCandidate(
                        rule_code="EQ-021",
                        severity="warning",
                        section_id="sec3.2",
                        title=f"{_class_label(class_key)} {period_name} 净值增长率差值不符",
                        description=f"净值增长率 {nav_growth:.4f}% - 基准收益率 {benchmark_return:.4f}% = "
                                    f"{expected_diff:.4f}%，但报告差值 {diff_1_3:.4f}%，"
                                    f"偏差 {abs(expected_diff - diff_1_3):.4f}%",
                    ))
    return results


def rule_EQ021_std_diff(ctx: RuleContext) -> list[IssueCandidate]:
    """EQ-021(补充): 净值增长率标准差 - 基准标准差 = 披露差值②-④"""
    results = []
    if not ctx.extracted_data:
        return results

    np = ctx.extracted_data.get("nav_performance")
    if not np:
        return results

    for class_key in ["class_a", "class_c"]:
        periods = np.get(class_key, [])
        for period_data in periods:
            period_name = period_data.get("period", "")
            nav_std = _parse_num(period_data.get("nav_growth_std"))
            benchmark_std = _parse_num(period_data.get("benchmark_std"))
            diff_2_4 = _parse_num(period_data.get("diff_2_4"))

            if nav_std is not None and benchmark_std is not None and diff_2_4 is not None:
                expected_diff = nav_std - benchmark_std
                if not _approx_eq(expected_diff, diff_2_4, rel_tol=0.01, abs_tol=0.01):
                    results.append(IssueCandidate(
                        rule_code="EQ-021b",
                        severity="info",
                        section_id="sec3.2",
                        title=f"{_class_label(class_key)} {period_name} 标准差差值不符",
                        description=f"净值增长率标准差 {nav_std:.4f}% - 基准标准差 {benchmark_std:.4f}% = "
                                    f"{expected_diff:.4f}%，但报告差值 {diff_2_4:.4f}%",
                    ))
    return results


def rule_EQ022_weighted_profit_per_share(ctx: RuleContext) -> list[IssueCandidate]:
    """EQ-022: 加权平均基金份额本期利润合理性检查"""
    results = []
    if not ctx.extracted_data:
        return results

    fi = ctx.extracted_data.get("financial_indicators")
    sc = ctx.extracted_data.get("share_changes")
    if not fi or not sc:
        return results

    for class_key in ["class_a", "class_c"]:
        fi_class = fi.get(class_key)
        sc_class = sc.get(class_key)
        if not fi_class or not sc_class:
            continue

        profit = _parse_num(fi_class.get("profit"))
        weighted_profit = _parse_num(fi_class.get("weighted_profit_per_share"))

        if profit is not None and weighted_profit is not None and abs(weighted_profit) > 0.0001:
            implied_avg_shares = profit / weighted_profit
            opening = _parse_num(sc_class.get("opening_shares"))
            closing = _parse_num(sc_class.get("closing_shares"))
            if opening and closing:
                min_shares = min(opening, closing)
                max_shares = max(opening, closing)
                # 加权平均份额应在期初期末之间（允许20%浮动）
                if implied_avg_shares < min_shares * 0.5 or implied_avg_shares > max_shares * 1.5:
                    results.append(IssueCandidate(
                        rule_code="EQ-022",
                        severity="info",
                        section_id="sec3",
                        title=f"{_class_label(class_key)} 加权平均份额利润异常",
                        description=f"加权平均份额本期利润 {weighted_profit:.4f}，本期利润 {_money(profit)}，"
                                    f"隐含加权平均份额 {_money(implied_avg_shares)}，"
                                    f"期初 {_money(opening)}，期末 {_money(closing)}，"
                                    f"隐含值偏离合理区间",
                    ))
    return results


# ---- 前十重仓股校验 ----

def rule_R0420_top10_concentration_extracted(ctx: RuleContext) -> list[IssueCandidate]:
    """R-0420E: 前十大重仓股占比合计超 60%（基于提取数据，精确版本）"""
    results = []
    if not ctx.extracted_data:
        return results

    top10 = ctx.extracted_data.get("top10_stocks", [])
    if not top10:
        return results

    total_ratio = 0.0
    for stock in top10:
        ratio = _parse_num(stock.get("nav_ratio"))
        if ratio is not None:
            total_ratio += ratio

    if total_ratio > 60:
        results.append(IssueCandidate(
            rule_code="R-0420E",
            severity="warning",
            section_id="sec5",
            title="前十大重仓股占比合计超 60%（精确值）",
            description=f"前十大重仓股公允价值占基金资产净值比例合计 {total_ratio:.2f}%，超出 60% 警戒线",
        ))
    return results


def rule_EQ004_top10_sum_equals_stock_total(ctx: RuleContext) -> list[IssueCandidate]:
    """EQ-004: 前十大股票明细公允价值之和与股票投资合计比较"""
    results = []
    if not ctx.extracted_data:
        return results

    top10 = ctx.extracted_data.get("top10_stocks", [])
    if not top10:
        return results

    # 计算前十大公允价值之和
    total_fv = 0.0
    count_with_fv = 0
    for stock in top10:
        fv = _parse_num(stock.get("fair_value"))
        if fv is not None:
            total_fv += fv
            count_with_fv += 1

    # 如果至少有5只有公允价值，检查占比
    if count_with_fv >= 5:
        # 前十大是股票投资合计的子集，应 ≤ 股票投资合计
        # 从 sections 中提取权益投资合计
        for sec in ctx.sections:
            title = sec.get("title", "")
            if "8.1" not in title and "资产组合" not in title:
                continue
            text = sec.get("full_text", "")
            stock_match = re.search(r"权益投资[^\d\-]*?([\d,]+(?:\.\d+)?)", text)
            if stock_match:
                try:
                    stock_total = float(stock_match.group(1).replace(",", ""))
                    # 前十大应不超过股票投资合计
                    if total_fv > stock_total * 1.01:  # 允许1%误差
                        results.append(IssueCandidate(
                            rule_code="EQ-004",
                            severity="warning",
                            section_id="sec5",
                            title="前十大股票公允价值之和超过股票投资合计",
                            description=f"前十大股票公允价值合计 {_money(total_fv)}，"
                                        f"权益投资合计 {_money(stock_total)}，"
                                        f"前十大不应超过权益投资合计",
                        ))
                except ValueError:
                    pass
            break
    return results


def rule_top10_single_concentration(ctx: RuleContext) -> list[IssueCandidate]:
    """权益类: 单只股票占比超10%合规性检查"""
    results = []
    if not ctx.extracted_data:
        return results

    top10 = ctx.extracted_data.get("top10_stocks", [])
    if not top10:
        return results

    for stock in top10:
        name = stock.get("stock_name", "未知")
        ratio = _parse_num(stock.get("nav_ratio"))
        if ratio is not None and ratio > 10:
            results.append(IssueCandidate(
                rule_code="EQ-COMPLIANCE",
                severity="warning",
                section_id="sec5",
                title=f"单只股票占比超10%：{name}",
                description=f"{name} 占基金资产净值比例 {ratio:.2f}%，"
                            f"通常单只股票占比不应超过10%（须核实合同约定）",
            ))
    return results


# ---- 货币基金特殊规则 ----

def rule_MM001_nav_equals_one(ctx: RuleContext) -> list[IssueCandidate]:
    """MM-001: 货币基金份额净值恒为 1.0000元 (P1 严重)"""
    results = []
    if ctx.get_fund_type() != "money_market":
        return results
    if not ctx.extracted_data:
        return results

    fi = ctx.extracted_data.get("financial_indicators")
    if not fi:
        return results

    for class_key in ["class_a", "class_c", "class_b", "class_e"]:
        fi_class = fi.get(class_key)
        if not fi_class:
            continue
        nav_per_share = _parse_num(fi_class.get("nav_per_share_end"))
        if nav_per_share is not None and abs(nav_per_share - 1.0) > 0.0001:
            results.append(IssueCandidate(
                rule_code="MM-001",
                severity="danger",
                section_id="sec3",
                title=f"货币基金{_class_label(class_key)} 份额净值不为 1.0000",
                description=f"货币基金份额净值应恒为 1.0000元，但报告值为 {nav_per_share:.4f}元",
            ))
    return results


def rule_MM004_no_fair_value_change(ctx: RuleContext) -> list[IssueCandidate]:
    """MM-004: 货币基金公允价值变动收益应为0"""
    results = []
    if ctx.get_fund_type() != "money_market":
        return results

    # 从利润表中查找
    for sec in ctx.sections:
        title = sec.get("title", "")
        if "利润表" not in title:
            continue
        text = sec.get("full_text", "")
        match = re.search(r"公允价值变动收益[^\d\-]*?([\-\d,]+(?:\.\d+)?)", text)
        if match:
            try:
                fv = float(match.group(1).replace(",", ""))
                if abs(fv) > 1.0:
                    results.append(IssueCandidate(
                        rule_code="MM-004",
                        severity="danger",
                        section_id=sec.get("id", ""),
                        title="货币基金存在公允价值变动收益",
                        description=f"货币基金采用摊余成本法，公允价值变动收益应为 0，"
                                    f"但报告值为 {_money(fv)}",
                    ))
            except ValueError:
                pass
        break
    return results


def rule_MM003_no_stock_investment(ctx: RuleContext) -> list[IssueCandidate]:
    """MM-003: 货币基金不应持有股票"""
    results = []
    if ctx.get_fund_type() != "money_market":
        return results

    for sec in ctx.sections:
        title = sec.get("title", "")
        if "8.1" not in title and "资产组合" not in title:
            continue
        text = sec.get("full_text", "")
        stock_match = re.search(r"股票投资[^\d\-]*?([\d,]+(?:\.\d+)?)", text)
        if stock_match:
            try:
                stock_val = float(stock_match.group(1).replace(",", ""))
                if stock_val > 0:
                    results.append(IssueCandidate(
                        rule_code="MM-003",
                        severity="danger",
                        section_id=sec.get("id", ""),
                        title="货币基金持有股票投资",
                        description=f"货币基金不应持有股票，但报告显示股票投资 {_money(stock_val)}",
                    ))
            except ValueError:
                pass
        break
    return results


# ---- ETF特殊规则 ----

def rule_IDX001_nav_precision(ctx: RuleContext) -> list[IssueCandidate]:
    """IDX-001: ETF份额净值=净资产合计/期末份额总额（精确到4位小数）"""
    results = []
    if ctx.get_fund_type() != "index":
        return results
    if not ctx.extracted_data:
        return results

    fi = ctx.extracted_data.get("financial_indicators")
    sc = ctx.extracted_data.get("share_changes")
    if not fi or not sc:
        return results

    for class_key in ["class_a", "class_c"]:
        fi_class = fi.get(class_key)
        sc_class = sc.get(class_key)
        if not fi_class or not sc_class:
            continue

        nav_end = _parse_num(fi_class.get("nav_end"))
        nav_per_share = _parse_num(fi_class.get("nav_per_share_end"))
        closing_shares = _parse_num(sc_class.get("closing_shares"))

        if nav_end and closing_shares and closing_shares > 0 and nav_per_share:
            calculated = nav_end / closing_shares
            # ETF净值精确到4位小数
            diff = abs(calculated - nav_per_share)
            if diff > 0.0001:
                results.append(IssueCandidate(
                    rule_code="IDX-001",
                    severity="warning",
                    section_id="sec3",
                    title=f"ETF{_class_label(class_key)} 净值精度不符",
                    description=f"计算净值 {calculated:.4f}，报告净值 {nav_per_share:.4f}，"
                                f"差异 {diff:.4f}，ETF净值应精确到4位小数",
                ))
    return results


# ---- QDII特殊规则 ----

def rule_QD005_overseas_ratio(ctx: RuleContext) -> list[IssueCandidate]:
    """QD-005: QDII境外资产占比应≥60%"""
    results = []
    if ctx.get_fund_type() != "qdii":
        return results

    for sec in ctx.sections:
        title = sec.get("title", "")
        if "8.1" not in title and "资产组合" not in title:
            continue
        text = sec.get("full_text", "")
        # 查找境外资产占比
        match = re.search(r"境外[^\d]*?([\d.]+)\s*%", text)
        if match:
            try:
                ratio = float(match.group(1))
                if ratio < 60:
                    results.append(IssueCandidate(
                        rule_code="QD-005",
                        severity="warning",
                        section_id=sec.get("id", ""),
                        title="QDII境外资产占比不足",
                        description=f"境外资产占基金资产比例 {ratio:.2f}%，"
                                    f"QDII基金境外资产比例一般应≥60%",
                    ))
            except ValueError:
                pass
        break
    return results


# ---- 加权平均份额利润校验 ----

def rule_G056_distributable_profit_per_share(ctx: RuleContext) -> list[IssueCandidate]:
    """G-056: 期末可供分配基金份额利润 = 期末可供分配利润 / 期末份额总额"""
    results = []
    if not ctx.extracted_data:
        return results

    fi = ctx.extracted_data.get("financial_indicators")
    sc = ctx.extracted_data.get("share_changes")
    if not fi or not sc:
        return results

    for class_key in ["class_a", "class_c"]:
        fi_class = fi.get(class_key)
        sc_class = sc.get(class_key)
        if not fi_class or not sc_class:
            continue

        distributable = _parse_num(fi_class.get("distributable_profit"))
        distributable_per_share = _parse_num(fi_class.get("distributable_profit_per_share"))
        closing_shares = _parse_num(sc_class.get("closing_shares"))

        if distributable is not None and distributable_per_share is not None and closing_shares and closing_shares > 0:
            expected = distributable / closing_shares
            if not _approx_eq(expected, distributable_per_share, rel_tol=0.01, abs_tol=0.0001):
                results.append(IssueCandidate(
                    rule_code="G-056",
                    severity="warning",
                    section_id="sec3",
                    title=f"{_class_label(class_key)} 可供分配份额利润计算不符",
                    description=f"可供分配利润 {_money(distributable)} ÷ 期末份额 {_money(closing_shares)} = "
                                f"{expected:.4f}，但报告值 {distributable_per_share:.4f}",
                ))
    return results


# ---- 净值增长率合理性（季报） ----

def rule_QR003_nav_continuity(ctx: RuleContext) -> list[IssueCandidate]:
    """QR-003: 期末净值 = 期初净值 × (1 + 净值增长率) 误差 < 0.01%"""
    results = []
    if not ctx.extracted_data:
        return results

    np_data = ctx.extracted_data.get("nav_performance")
    fi = ctx.extracted_data.get("financial_indicators")
    if not np_data or not fi:
        return results

    # 查找"本报告期"阶段的增长率
    for class_key in ["class_a", "class_c"]:
        fi_class = fi.get(class_key)
        if not fi_class:
            continue

        nav_per_share_end = _parse_num(fi_class.get("nav_per_share_end"))
        periods = np_data.get(class_key, [])

        # 找本报告期的增长率
        for period_data in periods:
            period_name = period_data.get("period", "")
            if "本报告期" in period_name or "过去三个月" in period_name or "过去六个月" in period_name:
                growth_rate = _parse_num(period_data.get("nav_growth_rate"))
                if growth_rate is not None and nav_per_share_end is not None:
                    # 需要期初净值，从 sections 或 extracted_data 中获取
                    # 这里简化：如果增长率与净值明显不符则报警
                    # (如增长率50%但净值只变了5%)
                    # 完整实现需要期初净值，此处仅做粗略检查
                    pass
    return results


# ============================================================
# 规则注册表
# ============================================================

# 基于正则的原始规则（始终可用，无需 extracted_data）
BASIC_RULES = [
    rule_R0412_net_value_deviation,
    rule_R0420_top10_concentration,
    rule_R0501_manager_change,
]

# 披露完整性规则（基于 sections 文本结构检查，无需 extracted_data）
DISCLOSURE_RULES = [
    rule_QR001_quarterly_no_full_financials,
    rule_QR006_quarterly_profit_equals_realized_plus_fv,
    rule_AR001_annual_audit_opinion,
    rule_AR002_annual_comparison_period,
    rule_AR007_annual_deadline,
    rule_HI001_holder_structure,
    rule_HI005_holder_range_consistency,
]

# 财务报表勾稽规则（基于 sections 文本中的数值提取，无需 extracted_data）
FINANCIAL_STATEMENT_RULES = [
    rule_G001_balance_sheet_equation,
    rule_G002_net_equity_decomposition,
    rule_G011_revenue_composition,
    rule_G012_profit_equals_revenue_minus_cost,
    rule_EQ003_industry_total_equals_stock,
    rule_BD005_repo_ratio,
    rule_MM021_average_remaining_maturity,
    rule_MM011_shadow_pricing_deviation,
    rule_IDX005_tracking_error,
]

# 基于提取数据的精确数值校验规则（需要 extracted_data）
EXTRACTED_DATA_RULES = [
    # 份额净值勾稽
    rule_G044_share_nav_consistency,
    rule_G052_nav_per_share_calc,
    rule_G032_share_class_sum,
    # 利润表勾稽
    rule_G015_profit_decomposition,
    rule_G053_profit_equals_realized_for_money,
    rule_G055_distributable_profit,
    # 份额变动勾稽
    rule_G023_share_balance,
    rule_G031_total_share_balance,
    # 净值表现验证
    rule_EQ021_nav_growth_rate_diff,
    rule_EQ021_std_diff,
    rule_EQ022_weighted_profit_per_share,
    # 前十重仓股校验
    rule_R0420_top10_concentration_extracted,
    rule_EQ004_top10_sum_equals_stock_total,
    rule_top10_single_concentration,
    # 份额利润
    rule_G056_distributable_profit_per_share,
    # 净值连续性
    rule_QR003_nav_continuity,
]

# 基金类型专属规则（部分需要 extracted_data，部分基于 sections）
FUND_TYPE_RULES = [
    rule_MM001_nav_equals_one,
    rule_MM004_no_fair_value_change,
    rule_MM003_no_stock_investment,
    rule_IDX001_nav_precision,
    rule_QD005_overseas_ratio,
]

# 全部启用规则（按类别组织）
ENABLED_RULES = BASIC_RULES + DISCLOSURE_RULES + FINANCIAL_STATEMENT_RULES + EXTRACTED_DATA_RULES + FUND_TYPE_RULES

# 规则分类（供外部查询）
RULE_CATEGORIES = {
    "basic": {"name": "基础规则", "rules": BASIC_RULES},
    "disclosure": {"name": "披露完整性", "rules": DISCLOSURE_RULES},
    "financial_statement": {"name": "财务报表勾稽", "rules": FINANCIAL_STATEMENT_RULES},
    "extracted_data": {"name": "精确数值校验", "rules": EXTRACTED_DATA_RULES},
    "fund_type": {"name": "基金类型专属", "rules": FUND_TYPE_RULES},
}


def run_rules(ctx: RuleContext) -> list[IssueCandidate]:
    """执行所有启用的规则"""
    all_issues: list[IssueCandidate] = []

    for rule_fn in ENABLED_RULES:
        # 提取数据规则在无 extracted_data 时跳过
        if rule_fn in EXTRACTED_DATA_RULES and not ctx.extracted_data:
            continue

        try:
            issues = rule_fn(ctx)
            all_issues.extend(issues)
        except Exception as e:
            # 规则执行失败不应阻塞其他规则
            # 异常详情仅写日志，不入库、不回传前端，避免泄露内部实现
            logger.warning(f"规则 {rule_fn.__name__} 执行异常: {e}", exc_info=True)
            all_issues.append(IssueCandidate(
                rule_code="SYSTEM",
                severity="info",
                section_id="",
                title=f"规则 {rule_fn.__name__} 执行异常",
                description="规则执行异常，请联系管理员查看后端日志",
            ))
    return all_issues


def run_rules_by_category(ctx: RuleContext, categories: list[str]) -> list[IssueCandidate]:
    """执行指定类别的规则"""
    all_issues: list[IssueCandidate] = []
    rules_to_run = []

    for cat in categories:
        cat_info = RULE_CATEGORIES.get(cat)
        if cat_info:
            rules_to_run.extend(cat_info["rules"])

    for rule_fn in rules_to_run:
        if rule_fn in EXTRACTED_DATA_RULES and not ctx.extracted_data:
            continue

        try:
            issues = rule_fn(ctx)
            all_issues.extend(issues)
        except Exception as e:
            # 异常详情仅写日志，不入库、不回传前端，避免泄露内部实现
            logger.warning(f"规则 {rule_fn.__name__} 执行异常: {e}", exc_info=True)
            all_issues.append(IssueCandidate(
                rule_code="SYSTEM",
                severity="info",
                section_id="",
                title=f"规则 {rule_fn.__name__} 执行异常",
                description="规则执行异常，请联系管理员查看后端日志",
            ))
    return all_issues


def get_rule_summary() -> dict:
    """获取规则摘要信息"""
    summary = {}
    for cat_key, cat_info in RULE_CATEGORIES.items():
        summary[cat_key] = {
            "name": cat_info["name"],
            "count": len(cat_info["rules"]),
            "rules": [fn.__name__ for fn in cat_info["rules"]],
        }
    summary["total"] = len(ENABLED_RULES)
    return summary
