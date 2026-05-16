"""报告模板注册中心 — 根据报告类型匹配对应的审核模板

设计原则：
1. 模板定义与注册逻辑分离，新增模板只需调用 register_template()
2. 报告类型 → 模板 映射集中管理，支持运行时动态扩展
3. 模板包含预期章节、数据提取规则、文字审核范围
4. 支持模板继承：季度报告模板可继承年报基模板并裁剪章节

用法：
    from ..services.report_template import ReportTemplateRegistry, PreprocessingContext

    # 查询模板
    template = ReportTemplateRegistry.match("annual")

    # 注册自定义模板
    ReportTemplateRegistry.register(custom_template)

    # 构建预处理上下文
    ctx = PreprocessingContext.from_template(template, fund_type="混合型")
"""

import re
import logging
from dataclasses import dataclass, field
from typing import Optional

logger = logging.getLogger(__name__)


# ============================================================
# 数据模型
# ============================================================

@dataclass
class TemplateSection:
    """报告模板章节定义

    Attributes:
        section_id:   章节唯一标识（如 "important_notes"、"balance_sheet"）
        title_pattern: 章节标题匹配模式（正则表达式，用于从解析结果中定位章节）
        level:        标题层级（1=一级章节, 2=二级章节, ...）
        required:     是否为必填章节（缺失时生成 issue）
        content_type: 内容类型 — data(数据类) / text(文字类) / mixed(混合)
        description:  章节说明（供 LLM 和审核人员参考）
    """
    section_id: str
    title_pattern: str
    level: int
    required: bool
    content_type: str  # "data" | "text" | "mixed"
    description: str = ""

    # 编译后的正则（懒加载）
    _compiled_pattern: re.Pattern | None = field(default=None, repr=False)

    @property
    def pattern(self) -> re.Pattern:
        """编译并缓存正则表达式"""
        if self._compiled_pattern is None:
            try:
                object.__setattr__(self, "_compiled_pattern", re.compile(self.title_pattern))
            except re.error:
                # 正则语法错误时降级为全文匹配
                logger.warning(f"章节正则编译失败: {self.section_id} / {self.title_pattern}")
                object.__setattr__(self, "_compiled_pattern", re.compile(re.escape(self.title_pattern)))
        return self._compiled_pattern

    def matches(self, title: str) -> bool:
        """判断章节标题是否匹配此模板章节"""
        return bool(self.pattern.search(title))


@dataclass
class ReportTemplate:
    """报告模板

    Attributes:
        template_id:    模板唯一标识（如 "annual"、"q1"）
        report_type:    对应的报告类型标识（如 "annual"、"semi"、"q1"-"q4"）
        display_name:   模板显示名称（如 "年度报告"）
        description:    模板说明
        sections:       预期章节列表
        parent_template: 父模板 ID（用于模板继承，如季报继承年报基模板）
        data_rules:     数据提取规则概要（详细规则由 ExtractionProfile 提供）
        text_audit_scope: 文字审核范围概要
    """
    template_id: str
    report_type: str
    display_name: str
    description: str = ""
    sections: list[TemplateSection] = field(default_factory=list)
    parent_template: str | None = None
    data_rules: dict = field(default_factory=dict)
    text_audit_scope: dict = field(default_factory=dict)

    def get_effective_sections(self) -> list[TemplateSection]:
        """获取有效章节列表（含父模板继承）

        如果指定了 parent_template，则合并父模板的章节；
        子模板中同 section_id 的章节会覆盖父模板的定义。
        """
        if not self.parent_template:
            return list(self.sections)

        parent = ReportTemplateRegistry.get(self.parent_template)
        if not parent:
            return list(self.sections)

        # 合并：子模板覆盖父模板的同 ID 章节
        child_ids = {s.section_id for s in self.sections}
        merged = [s for s in parent.get_effective_sections() if s.section_id not in child_ids]
        merged.extend(self.sections)
        return merged

    def find_section(self, title: str) -> TemplateSection | None:
        """根据章节标题匹配模板章节"""
        for sec in self.get_effective_sections():
            if sec.matches(title):
                return sec
        return None

    def match_sections(self, parsed_sections: list[dict]) -> dict[str, str]:
        """将解析出的章节匹配到模板章节

        Args:
            parsed_sections: 解析出的章节列表，每个元素含 "title" 键

        Returns:
            {template_section_id: parsed_section_title} 映射
        """
        matched = {}
        effective = self.get_effective_sections()
        for ps in parsed_sections:
            title = ps.get("title", "")
            for ts in effective:
                if ts.section_id not in matched and ts.matches(title):
                    matched[ts.section_id] = title
                    break
        return matched

    def get_missing_required(self, matched_ids: set[str]) -> list[TemplateSection]:
        """获取缺失的必填章节"""
        return [
            s for s in self.get_effective_sections()
            if s.required and s.section_id not in matched_ids
        ]


@dataclass
class PreprocessingContext:
    """预处理上下文（Stage 2 输出）

    携带模板匹配结果和结构化数据框架，供后续阶段使用。
    """
    template: ReportTemplate
    report_type: str
    fund_type: str = ""
    section_map: dict = field(default_factory=dict)     # template_section_id → matched_title
    missing_required: list = field(default_factory=list) # 缺失的必填章节
    data_rules: dict = field(default_factory=dict)       # 数据提取规则（来自 ExtractionProfile）
    text_audit_scope: dict = field(default_factory=dict) # 文字审核范围（来自 ExtractionProfile）
    metadata: dict = field(default_factory=dict)         # 扩展元数据

    @classmethod
    def from_template(
        cls,
        template: ReportTemplate,
        report_type: str = "",
        fund_type: str = "",
        data_rules: dict | None = None,
        text_audit_scope: dict | None = None,
    ) -> "PreprocessingContext":
        """从模板构建预处理上下文"""
        return cls(
            template=template,
            report_type=report_type or template.report_type,
            fund_type=fund_type,
            data_rules=data_rules or dict(template.data_rules),
            text_audit_scope=text_audit_scope or dict(template.text_audit_scope),
        )

    def apply_section_matching(self, parsed_sections: list[dict]) -> None:
        """应用章节匹配：将解析出的章节与模板章节对齐"""
        self.section_map = self.template.match_sections(parsed_sections)
        matched_ids = set(self.section_map.keys())
        self.missing_required = self.template.get_missing_required(matched_ids)

        if self.missing_required:
            missing_names = [s.section_id for s in self.missing_required]
            logger.warning(f"[Preprocess] 缺失必填章节: {missing_names}")

    @property
    def section_framework(self) -> dict:
        """构建章节匹配框架（供后续阶段快速查询）"""
        return {
            "template_id": self.template.template_id,
            "report_type": self.report_type,
            "section_map": self.section_map,
            "missing_required": [
                {"section_id": s.section_id, "title_pattern": s.title_pattern, "content_type": s.content_type}
                for s in self.missing_required
            ],
            "data_sections": [
                s.section_id for s in self.template.get_effective_sections()
                if s.content_type in ("data", "mixed") and s.section_id in self.section_map
            ],
            "text_sections": [
                s.section_id for s in self.template.get_effective_sections()
                if s.content_type in ("text", "mixed") and s.section_id in self.section_map
            ],
        }


# ============================================================
# 模板注册中心
# ============================================================

class ReportTemplateRegistry:
    """报告模板注册中心

    集中管理所有报告模板，支持注册、查询、匹配。
    通过 register() 方法扩展，新增模板无需修改注册中心代码。
    """
    _templates: dict[str, ReportTemplate] = {}

    @classmethod
    def register(cls, template: ReportTemplate) -> None:
        """注册一个报告模板"""
        cls._templates[template.template_id] = template
        logger.debug(f"注册报告模板: {template.template_id} ({template.display_name})")

    @classmethod
    def get(cls, template_id: str) -> ReportTemplate | None:
        """按 ID 查询模板"""
        return cls._templates.get(template_id)

    @classmethod
    def match(cls, report_type: str, fund_type: str = "") -> ReportTemplate:
        """根据报告类型匹配模板

        匹配策略：
        1. 精确匹配 report_type
        2. 季报统一匹配（q1-q4 → quarterly）
        3. 降级到 default 模板

        Args:
            report_type: 报告类型标识（annual/semi/q1/q2/q3/q4）
            fund_type:   基金类型（可选，用于未来按基金类型匹配模板）

        Returns:
            匹配的 ReportTemplate，无匹配时返回 default 模板
        """
        # 1. 精确匹配
        for t in cls._templates.values():
            if t.report_type == report_type:
                return t

        # 2. 季报统一匹配
        quarterly_types = {"q1", "q2", "q3", "q4"}
        if report_type in quarterly_types:
            for t in cls._templates.values():
                if t.report_type == "quarterly":
                    return t

        # 3. 中文别名匹配
        cn_map = {"年报": "annual", "半年报": "semi", "中报": "semi",
                  "季报": "quarterly", "一季报": "q1", "二季报": "q2",
                  "三季报": "q3", "四季报": "q4"}
        if report_type in cn_map:
            return cls.match(cn_map[report_type], fund_type)

        # 4. 降级到 default
        default = cls._templates.get("default")
        if default:
            logger.warning(f"[TemplateRegistry] 未匹配到报告类型 '{report_type}'，使用默认模板")
            return default

        raise ValueError(f"未注册的报告类型: {report_type}，且无默认模板")

    @classmethod
    def all_templates(cls) -> dict[str, ReportTemplate]:
        """返回所有已注册模板"""
        return dict(cls._templates)

    @classmethod
    def clear(cls) -> None:
        """清空所有模板（仅用于测试）"""
        cls._templates.clear()


# ============================================================
# 默认模板定义
# ============================================================

def _build_default_templates() -> list[ReportTemplate]:
    """构建默认报告模板集合

    基于公募基金定期报告披露规范定义，涵盖：
    - 年度报告（annual）：完整财务报表 + 审计报告
    - 半年度报告（semi）：简化财务报表，无审计报告
    - 季度报告（quarterly）：仅主要财务指标 + 投资组合 + 份额变动
    """

    # ---- 年报基模板（章节最完整） ----
    annual = ReportTemplate(
        template_id="annual",
        report_type="annual",
        display_name="年度报告",
        description="基金年度报告模板，含完整财务报表与审计报告",
        sections=[
            TemplateSection("important_notes", r"重要提示", 1, True, "text", "重要提示与声明"),
            TemplateSection("fund_overview", r"基金简介|基金产品概况|基金基本", 1, True, "mixed", "基金基本信息与产品概况"),
            TemplateSection("financial_indicators", r"主要财务指标|基金净值表现", 1, True, "data", "主要财务指标与净值表现"),
            TemplateSection("nav_performance", r"净值表现|基金份额净值", 2, True, "data", "净值表现明细"),
            TemplateSection("profit_distribution", r"利润分配", 1, False, "data", "利润分配情况"),
            TemplateSection("manager_report", r"管理人报告", 1, True, "text", "基金管理人报告"),
            TemplateSection("custodian_report", r"托管人报告", 1, True, "text", "基金托管人报告"),
            TemplateSection("audit_report", r"审计报告", 1, True, "text", "审计报告（年报专属）"),
            TemplateSection("balance_sheet", r"资产负债表", 1, True, "data", "资产负债表"),
            TemplateSection("income_statement", r"利润表", 1, True, "data", "利润表"),
            TemplateSection("equity_changes", r"所有者权益变动|净资产变动", 1, True, "data", "所有者权益/净资产变动表"),
            TemplateSection("notes", r"报表附注|附注", 1, False, "mixed", "财务报表附注"),
            TemplateSection("portfolio", r"投资组合|投资组合报告", 1, True, "data", "投资组合报告"),
            TemplateSection("top10_holdings", r"前十.*股票|前十.*持仓|期末按公允价值", 2, True, "data", "前十大重仓股"),
            TemplateSection("top5_bonds", r"前五.*债券|期末按公允价值.*债券", 2, False, "data", "前五名债券投资"),
            TemplateSection("unit_holders", r"份额持有人|持有人信息", 1, False, "data", "基金份额持有人信息"),
            TemplateSection("unit_changes", r"份额变动|开放式基金份额", 1, True, "data", "开放式基金份额变动"),
            TemplateSection("major_events", r"重大事件|重大事项", 1, False, "text", "重大事件揭示"),
        ],
        data_rules={
            "financial_indicators": {
                "fields": ["total_net_assets", "nav_per_unit", "accumulated_nav", "period_profit", "period_profit_per_unit"],
                "cross_check": True,
            },
            "top10_holdings": {
                "fields": ["stock_code", "stock_name", "quantity", "market_value", "nav_ratio"],
                "sum_check": True,
                "sum_field": "nav_ratio",
                "max_sum": 80.0,
            },
            "unit_changes": {
                "fields": ["period_start", "period_end", "purchase", "redemption"],
                "continuity_check": True,
            },
            "balance_sheet": {
                "equation": "total_assets == total_liabilities + total_equity",
                "tolerance": 0.01,
            },
        },
        text_audit_scope={
            "important_notes": ["completeness", "compliance"],
            "manager_report": ["completeness", "compliance", "risk_disclosure"],
            "custodian_report": ["completeness", "compliance"],
            "audit_report": ["completeness", "format"],
            "major_events": ["completeness", "compliance"],
        },
    )

    # ---- 半年报模板（继承年报，裁剪审计相关章节） ----
    semi = ReportTemplate(
        template_id="semi",
        report_type="semi",
        display_name="半年度报告",
        description="基金半年度报告模板，含简化财务报表，无审计报告",
        parent_template="annual",
        sections=[
            # 覆盖年报审计报告为非必填
            TemplateSection("audit_report", r"审计报告", 1, False, "text", "审计报告（半年报通常无）"),
        ],
    )

    # ---- 季报模板（继承年报，大幅裁剪，仅保留关键章节） ----
    quarterly = ReportTemplate(
        template_id="quarterly",
        report_type="quarterly",
        display_name="季度报告",
        description="基金季度报告模板，仅披露主要财务指标、投资组合与份额变动",
        parent_template="annual",
        sections=[
            # 季报仅需以下章节，其余继承自年报的必填章节在此设为非必填
            TemplateSection("important_notes", r"重要提示", 1, True, "text", "重要提示与声明"),
            TemplateSection("fund_overview", r"基金产品概况|基金简介|基金基本", 1, True, "mixed", "基金产品概况"),
            TemplateSection("financial_indicators", r"主要财务指标|基金净值表现", 1, True, "data", "主要财务指标与净值表现"),
            TemplateSection("manager_report", r"管理人报告", 1, True, "text", "基金管理人报告"),
            TemplateSection("portfolio", r"投资组合|投资组合报告", 1, True, "data", "投资组合报告"),
            TemplateSection("top10_holdings", r"前十.*股票|前十.*持仓|期末按公允价值", 2, True, "data", "前十大重仓股"),
            TemplateSection("unit_changes", r"份额变动|开放式基金份额", 1, True, "data", "开放式基金份额变动"),
            TemplateSection("other_info", r"影响投资者决策|其他重要信息", 1, False, "mixed", "影响投资者决策的其他重要信息"),
            # 覆盖年报的必填章节为非必填（季报不含完整财报）
            TemplateSection("balance_sheet", r"资产负债表", 1, False, "data", "资产负债表（季报不含）"),
            TemplateSection("income_statement", r"利润表", 1, False, "data", "利润表（季报不含）"),
            TemplateSection("equity_changes", r"所有者权益变动|净资产变动", 1, False, "data", "净资产变动表（季报不含）"),
            TemplateSection("custodian_report", r"托管人报告", 1, False, "text", "托管人报告（季报不含）"),
            TemplateSection("audit_report", r"审计报告", 1, False, "text", "审计报告（季报不含）"),
            TemplateSection("nav_performance", r"净值表现|基金份额净值", 2, True, "data", "净值表现明细"),
            TemplateSection("profit_distribution", r"利润分配", 1, False, "data", "利润分配（季报不含）"),
            TemplateSection("notes", r"报表附注|附注", 1, False, "mixed", "报表附注（季报不含）"),
            TemplateSection("top5_bonds", r"前五.*债券", 2, False, "data", "前五名债券投资"),
            TemplateSection("unit_holders", r"份额持有人|持有人信息", 1, False, "data", "持有人信息（季报不含）"),
            TemplateSection("major_events", r"重大事件|重大事项", 1, False, "text", "重大事件（季报不含）"),
        ],
        data_rules={
            "financial_indicators": {
                "fields": ["total_net_assets", "nav_per_unit", "accumulated_nav", "period_profit", "period_profit_per_unit"],
                "cross_check": True,
            },
            "top10_holdings": {
                "fields": ["stock_code", "stock_name", "quantity", "market_value", "nav_ratio"],
                "sum_check": True,
                "sum_field": "nav_ratio",
                "max_sum": 80.0,
            },
            "unit_changes": {
                "fields": ["period_start", "period_end", "purchase", "redemption"],
                "continuity_check": True,
            },
        },
        text_audit_scope={
            "important_notes": ["completeness", "compliance"],
            "manager_report": ["completeness", "compliance", "risk_disclosure"],
            "other_info": ["completeness"],
        },
    )

    # ---- 兜底默认模板 ----
    default = ReportTemplate(
        template_id="default",
        report_type="default",
        display_name="通用报告",
        description="默认报告模板，仅包含最基础的必填章节",
        sections=[
            TemplateSection("important_notes", r"重要提示", 1, True, "text", "重要提示与声明"),
            TemplateSection("fund_overview", r"基金简介|基金产品概况|基金基本", 1, True, "mixed", "基金基本信息"),
            TemplateSection("financial_indicators", r"主要财务指标|基金净值表现", 1, True, "data", "主要财务指标"),
            TemplateSection("unit_changes", r"份额变动|开放式基金份额", 1, True, "data", "份额变动"),
        ],
    )

    return [annual, semi, quarterly, default]


def _auto_register():
    """模块导入时自动注册默认模板"""
    for template in _build_default_templates():
        ReportTemplateRegistry.register(template)


_auto_register()
