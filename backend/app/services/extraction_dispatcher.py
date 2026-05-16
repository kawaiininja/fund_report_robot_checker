"""内容提取调度器 — Stage 3 核心模块

职责：
  根据 PreprocessingContext 中的模板匹配结果，调度文本类/数值类两个提取通道，
  输出统一的 ExtractionOutput 供后续审核阶段消费。

架构：
  ┌──────────────────────────────────────────────────┐
  │           ExtractionDispatcher (调度器)            │
  │                                                  │
  │  PreprocessingContext                            │
  │    ├─ section_framework.data_sections ──► 数值提取 │
  │    └─ section_framework.text_sections ──► 文本提取 │
  │                                                  │
  │  数值提取 (NumericalExtractor)                    │
  │    └─ 基于 data_rules + 正则/规则 → 精确数值       │
  │                                                  │
  │  文本提取 (TextExtractor)                        │
  │    └─ 基于 text_audit_scope + LLM → 语义内容      │
  │                                                  │
  │  合并 → ExtractionOutput                         │
  └──────────────────────────────────────────────────┘

扩展性：
  - 新增基金类型：注册 ExtractionRuleSet 到 _RULE_SET_REGISTRY
  - 新增提取规则：向对应 ExtractionRuleSet 添加 rule
  - 新增提取维度：在 TextExtractionTask 中新增任务类型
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
class NumericalValue:
    """单个数值提取结果

    Attributes:
        field_name:  字段名（如 "nav_per_unit"、"total_assets"）
        value:       提取的值（字符串形式，保留原始精度）
        source_text: 值的来源文本片段（用于溯源与校验）
        section_id:  所属章节 ID
        confidence:  置信度 0.0-1.0（正则精确匹配为 1.0）
    """
    field_name: str
    value: str
    source_text: str = ""
    section_id: str = ""
    confidence: float = 1.0


@dataclass
class NumericalExtractionResult:
    """数值提取结果

    Attributes:
        rule_id:    规则 ID（如 "balance_sheet_equation"）
        rule_name:  规则名称（如 "资产负债表平衡校验"）
        values:     提取的数值列表
        passed:     规则校验是否通过
        detail:     校验详情（如差异值）
    """
    rule_id: str
    rule_name: str
    values: list[NumericalValue] = field(default_factory=list)
    passed: bool | None = None
    detail: str = ""


@dataclass
class TextExtractionItem:
    """单条文本提取结果

    Attributes:
        section_id:     章节标识
        section_title:  章节标题
        dimension:      审核维度（completeness/compliance/risk_disclosure/format/consistency）
        finding:        提取的文本发现
        evidence:       引用原文（用于溯源）
    """
    section_id: str
    section_title: str
    dimension: str
    finding: str
    evidence: str = ""


@dataclass
class ExtractionOutput:
    """Stage 3 统一输出

    Attributes:
        template_id:       匹配的模板 ID
        report_type:       报告类型
        fund_type:         基金类型
        numerical_results:  数值提取结果列表
        text_results:      文本提取结果列表
        data_section_ids:  数据类章节 ID 列表（已匹配）
        text_section_ids:  文字类章节 ID 列表（已匹配）
        metadata:          扩展元数据
    """
    template_id: str
    report_type: str
    fund_type: str = ""
    numerical_results: list[NumericalExtractionResult] = field(default_factory=list)
    text_results: list[TextExtractionItem] = field(default_factory=list)
    data_section_ids: list[str] = field(default_factory=list)
    text_section_ids: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

    @property
    def total_numerical_values(self) -> int:
        """数值提取总条数"""
        return sum(len(r.values) for r in self.numerical_results)

    @property
    def total_text_findings(self) -> int:
        """文本发现总条数"""
        return len(self.text_results)

    @property
    def failed_checks(self) -> list[NumericalExtractionResult]:
        """未通过的数值校验"""
        return [r for r in self.numerical_results if r.passed is False]

    @property
    def pending_checks(self) -> list[NumericalExtractionResult]:
        """待校验的数值提取（passed is None，未执行校验）"""
        return [r for r in self.numerical_results if r.passed is None]

    def to_dict(self) -> dict:
        """序列化为字典（供写入 parsed_structure）"""
        return {
            "template_id": self.template_id,
            "report_type": self.report_type,
            "fund_type": self.fund_type,
            "data_section_ids": self.data_section_ids,
            "text_section_ids": self.text_section_ids,
            "numerical_summary": {
                "total_values": self.total_numerical_values,
                "total_rules": len(self.numerical_results),
                "passed_checks": len([r for r in self.numerical_results if r.passed is True]),
                "failed_checks": len(self.failed_checks),
            },
            "text_summary": {
                "total_findings": self.total_text_findings,
                "by_dimension": self._findings_by_dimension(),
            },
            "failed_rules": [
                {"rule_id": r.rule_id, "rule_name": r.rule_name, "detail": r.detail}
                for r in self.failed_checks
            ],
        }

    def _findings_by_dimension(self) -> dict[str, int]:
        """按维度统计文本发现"""
        counts: dict[str, int] = {}
        for item in self.text_results:
            counts[item.dimension] = counts.get(item.dimension, 0) + 1
        return counts


# ============================================================
# 数值提取规则
# ============================================================

@dataclass
class NumericalExtractionRule:
    """数值提取规则

    Attributes:
        rule_id:      规则唯一标识
        rule_name:    规则名称
        target_section: 目标章节 ID（如 "balance_sheet"）
        patterns:     提取正则列表（按优先级排序）
        field_names:  字段名列表（与正则捕获组对应）
        check_type:   校验类型 — equation(等式) / sum_check(合计) / range(范围) / none(不校验)
        check_config: 校验配置
    """
    rule_id: str
    rule_name: str
    target_section: str
    patterns: list[str]
    field_names: list[str]
    check_type: str = "none"
    check_config: dict = field(default_factory=dict)

    # 编译后的正则列表（懒加载）
    _compiled: list[re.Pattern] | None = field(default=None, repr=False)

    @property
    def compiled_patterns(self) -> list[re.Pattern]:
        """编译并缓存正则表达式"""
        if self._compiled is None:
            compiled = []
            for p in self.patterns:
                try:
                    compiled.append(re.compile(p))
                except re.error:
                    logger.warning(f"数值提取规则正则编译失败: {self.rule_id} / {p}")
            object.__setattr__(self, "_compiled", compiled)
        return self._compiled

    def extract(self, section_text: str, section_id: str = "") -> NumericalExtractionResult:
        """从章节文本中提取数值"""
        result = NumericalExtractionResult(
            rule_id=self.rule_id,
            rule_name=self.rule_name,
        )

        for pattern in self.compiled_patterns:
            match = pattern.search(section_text)
            if match:
                groups = match.groups()
                for i, field_name in enumerate(self.field_names):
                    if i < len(groups) and groups[i] is not None:
                        val = groups[i].replace(",", "").replace("，", "")
                        result.values.append(NumericalValue(
                            field_name=field_name,
                            value=val,
                            source_text=match.group(0),
                            section_id=section_id,
                            confidence=1.0,
                        ))
                break  # 第一个匹配即可

        # 执行校验
        if result.values:
            result = self._check(result)

        return result

    def _check(self, result: NumericalExtractionResult) -> NumericalExtractionResult:
        """根据 check_type 执行校验"""
        if self.check_type == "equation":
            result = self._check_equation(result)
        elif self.check_type == "sum_check":
            result = self._check_sum(result)
        elif self.check_type == "range":
            result = self._check_range(result)
        return result

    def _check_equation(self, result: NumericalExtractionResult) -> NumericalExtractionResult:
        """等式校验: a == b + c"""
        config = self.check_config
        left_fields = config.get("left", [])
        right_fields = config.get("right", [])
        tolerance = config.get("tolerance", 0.01)

        val_map = {v.field_name: v.value for v in result.values}

        try:
            left_val = sum(float(val_map.get(f, "0")) for f in left_fields)
            right_val = sum(float(val_map.get(f, "0")) for f in right_fields)
            diff = abs(left_val - right_val)
            result.passed = diff <= tolerance
            if not result.passed:
                result.detail = f"{left_val:.2f} ≠ {right_val:.2f}（差异 {diff:.2f}，容差 {tolerance}）"
        except (ValueError, TypeError) as e:
            result.passed = None
            result.detail = f"校验计算失败: {e}"

        return result

    def _check_sum(self, result: NumericalExtractionResult) -> NumericalExtractionResult:
        """合计校验: sum(fields) <= max_sum"""
        config = self.check_config
        sum_fields = config.get("sum_fields", [])
        max_sum = config.get("max_sum", 100.0)

        val_map = {v.field_name: v.value for v in result.values}

        try:
            total = sum(float(val_map.get(f, "0")) for f in sum_fields)
            result.passed = total <= max_sum
            if not result.passed:
                result.detail = f"合计 {total:.2f}% 超过上限 {max_sum}%"
        except (ValueError, TypeError) as e:
            result.passed = None
            result.detail = f"合计校验失败: {e}"

        return result

    def _check_range(self, result: NumericalExtractionResult) -> NumericalExtractionResult:
        """范围校验: min <= value <= max"""
        config = self.check_config
        field = config.get("field", "")
        min_val = config.get("min")
        max_val = config.get("max")

        val_map = {v.field_name: v.value for v in result.values}

        try:
            v = float(val_map.get(field, "0"))
            checks = []
            if min_val is not None:
                checks.append(v >= min_val)
            if max_val is not None:
                checks.append(v <= max_val)
            result.passed = all(checks) if checks else None
            if result.passed is False:
                result.detail = f"值 {v} 不在 [{min_val}, {max_val}] 范围内"
        except (ValueError, TypeError) as e:
            result.passed = None
            result.detail = f"范围校验失败: {e}"

        return result


# ============================================================
# 提取规则集（按基金类型/报告模板注册）
# ============================================================

@dataclass
class ExtractionRuleSet:
    """提取规则集 — 对应特定模板 + 基金类型的规则组合

    Attributes:
        rule_set_id:  规则集唯一标识（如 "annual_equity"、"quarterly_bond"）
        template_id:  模板 ID（如 "annual"、"quarterly"）
        fund_type:    基金类型（如 "equity"、"bond"、"index"；空字符串=通用）
        numerical_rules: 数值提取规则列表
        text_dimensions:  文本提取维度列表（用于指导 LLM 提取关注点）
        priority:     优先级（数值越大优先级越高，同条件时取高优先级）
    """
    rule_set_id: str
    template_id: str
    fund_type: str = ""  # 空=通用
    numerical_rules: list[NumericalExtractionRule] = field(default_factory=list)
    text_dimensions: list[str] = field(default_factory=list)
    priority: int = 0


class ExtractionRuleSetRegistry:
    """提取规则集注册中心"""
    _registry: list[ExtractionRuleSet] = []

    @classmethod
    def register(cls, rule_set: ExtractionRuleSet) -> None:
        """注册提取规则集"""
        cls._registry.append(rule_set)
        logger.debug(f"注册提取规则集: {rule_set.rule_set_id} (template={rule_set.template_id}, fund_type={rule_set.fund_type})")

    @classmethod
    def match(cls, template_id: str, fund_type: str = "") -> ExtractionRuleSet | None:
        """匹配最合适的规则集

        匹配策略：
        1. 模板 + 基金类型精确匹配（优先级最高的）
        2. 模板匹配 + 基金类型为空（通用规则集）
        3. 返回 None（无匹配）
        """
        candidates = []

        for rs in cls._registry:
            if rs.template_id != template_id:
                continue
            if rs.fund_type and rs.fund_type != fund_type:
                continue
            # fund_type 为空表示通用，匹配度低于精确匹配
            priority = rs.priority + (100 if rs.fund_type == fund_type else 0)
            candidates.append((priority, rs))

        if not candidates:
            return None

        candidates.sort(key=lambda x: x[0], reverse=True)
        return candidates[0][1]

    @classmethod
    def all_rule_sets(cls) -> list[ExtractionRuleSet]:
        """返回所有已注册规则集"""
        return list(cls._registry)

    @classmethod
    def clear(cls) -> None:
        """清空（仅用于测试）"""
        cls._registry.clear()


# ============================================================
# 数值提取器
# ============================================================

class NumericalExtractor:
    """数值提取器 — 基于规则从章节文本中精确提取数值

    工作流程：
    1. 从 ExtractionRuleSet 获取适用的数值提取规则
    2. 遍历规则，按 target_section 定位章节文本
    3. 用正则从文本中提取数值
    4. 执行规则内置校验（等式/合计/范围）
    """

    def __init__(self, rule_set: ExtractionRuleSet):
        self.rule_set = rule_set

    def extract(
        self,
        sections: list[dict],
        section_map: dict[str, str],
    ) -> list[NumericalExtractionResult]:
        """执行数值提取

        Args:
            sections: 解析出的章节列表（每个含 title, full_text 等键）
            section_map: 模板章节映射 {template_section_id: matched_title}

        Returns:
            数值提取结果列表
        """
        results = []

        # 构建标题→文本映射
        title_to_text = {}
        for sec in sections:
            title = sec.get("title", "")
            full_text = sec.get("full_text", sec.get("text", ""))
            title_to_text[title] = full_text

        for rule in self.rule_set.numerical_rules:
            # 按 target_section 定位章节文本
            section_text = ""
            section_id = rule.target_section

            # 1. 优先通过 section_map 中的 matched_title 查找
            matched_title = section_map.get(rule.target_section, "")
            if matched_title and matched_title in title_to_text:
                section_text = title_to_text[matched_title]
            else:
                # 2. 遍历 sections 按 target_section 关键词匹配
                for sec in sections:
                    title = sec.get("title", "")
                    if rule.target_section.replace("_", " ") in title.lower() or \
                       rule.target_section in title.lower():
                        section_text = sec.get("full_text", sec.get("text", ""))
                        break

            if not section_text:
                # 无目标章节文本，记录空结果
                results.append(NumericalExtractionResult(
                    rule_id=rule.rule_id,
                    rule_name=rule.rule_name,
                    passed=None,
                    detail=f"未找到目标章节: {rule.target_section}",
                ))
                continue

            # 执行提取
            result = rule.extract(section_text, section_id)
            results.append(result)

            if result.values:
                logger.debug(f"数值提取: {rule.rule_id} → {len(result.values)} values, passed={result.passed}")
            else:
                logger.debug(f"数值提取: {rule.rule_id} → 未匹配到数值")

        return results


# ============================================================
# 文本提取器
# ============================================================

class TextExtractor:
    """文本提取器 — 基于 LLM 对文字类章节进行语义提取

    工作流程：
    1. 从 PreprocessingContext.text_audit_scope 获取审核维度
    2. 筛选文字类/混合类章节
    3. 按维度对每个章节调用 LLM 提取关键发现
    4. 输出 TextExtractionItem 列表
    """

    def __init__(self, text_audit_scope: dict | None = None):
        """
        Args:
            text_audit_scope: 文字审核范围 {section_id: [dimension, ...]}
        """
        self.text_audit_scope = text_audit_scope or {}

    async def extract(
        self,
        sections: list[dict],
        section_map: dict[str, str],
        text_section_ids: list[str],
        llm_client=None,
    ) -> list[TextExtractionItem]:
        """执行文本提取

        Args:
            sections: 解析出的章节列表
            section_map: 模板章节映射
            text_section_ids: 文字类章节 ID 列表
            llm_client: LLM 客户端（None 则跳过 LLM 提取）

        Returns:
            文本提取结果列表
        """
        results = []

        # 构建章节查找映射
        title_to_section = {sec.get("title", ""): sec for sec in sections}

        # 筛选目标章节
        target_sections = self._resolve_target_sections(sections, section_map, text_section_ids)

        for section_id, section_data in target_sections.items():
            title = section_data.get("title", "")
            full_text = section_data.get("full_text", section_data.get("text", ""))
            dimensions = self.text_audit_scope.get(section_id, ["completeness"])

            if not full_text:
                continue

            # 按维度提取
            for dimension in dimensions:
                if llm_client:
                    items = await self._extract_with_llm(
                        llm_client, section_id, title, full_text, dimension,
                    )
                    results.extend(items)
                else:
                    # 无 LLM 时，基于规则做基础完整性检查
                    items = self._extract_by_rules(
                        section_id, title, full_text, dimension,
                    )
                    results.extend(items)

        return results

    def _resolve_target_sections(
        self,
        sections: list[dict],
        section_map: dict[str, str],
        text_section_ids: list[str],
    ) -> dict[str, dict]:
        """将模板章节映射到解析出的实际章节数据"""
        resolved = {}

        # section_map: {template_section_id: matched_title}
        for sid in text_section_ids:
            matched_title = section_map.get(sid)
            if not matched_title:
                continue
            for sec in sections:
                if sec.get("title") == matched_title:
                    resolved[sid] = sec
                    break

        return resolved

    async def _extract_with_llm(
        self,
        llm_client,
        section_id: str,
        title: str,
        full_text: str,
        dimension: str,
    ) -> list[TextExtractionItem]:
        """使用 LLM 提取文本发现"""
        dimension_desc = {
            "completeness": "法定披露完整性",
            "compliance": "文字表述合规性",
            "risk_disclosure": "风险提示充分性",
            "format": "格式规范性",
            "consistency": "语义一致性",
        }

        prompt = (
            f"你是一位基金定期报告审核专家。请从以下章节中，针对「{dimension_desc.get(dimension, dimension)}」维度，"
            f"提取需要关注的关键发现。\n\n"
            f"章节标题：{title}\n\n"
            f"章节内容：\n{full_text[:4000]}\n\n"
            f"请以 JSON 列表格式输出，每个元素包含 finding（发现描述）和 evidence（引用原文）两个字段。"
            f"如无问题，输出空列表 []。"
        )

        items = []
        try:
            response = await llm_client.chat_json(prompt)
            findings = response if isinstance(response, list) else response.get("findings", [])

            for f in findings:
                if isinstance(f, dict):
                    items.append(TextExtractionItem(
                        section_id=section_id,
                        section_title=title,
                        dimension=dimension,
                        finding=f.get("finding", ""),
                        evidence=f.get("evidence", ""),
                    ))
        except Exception as e:
            logger.warning(f"LLM 文本提取失败: section={section_id}, dimension={dimension}, error={e}")

        return items

    def _extract_by_rules(
        self,
        section_id: str,
        title: str,
        full_text: str,
        dimension: str,
    ) -> list[TextExtractionItem]:
        """基于规则的文本提取（LLM 不可用时的降级方案）"""
        items = []

        if dimension == "completeness":
            # 基础完整性检查：检测常见缺失项
            completeness_patterns = {
                "重要提示": ["基金管理人", "基金托管人", "风险"],
                "管理人报告": ["基金净值", "投资策略", "业绩"],
            }
            required_keywords = completeness_patterns.get(title, [])
            for kw in required_keywords:
                if kw not in full_text:
                    items.append(TextExtractionItem(
                        section_id=section_id,
                        section_title=title,
                        dimension=dimension,
                        finding=f"章节「{title}」缺少关键词「{kw}」，可能存在披露不完整",
                        evidence="",
                    ))

        elif dimension == "format":
            # 格式规范检查：检测超长段落
            paragraphs = full_text.split("\n")
            for i, para in enumerate(paragraphs):
                if len(para) > 2000:
                    items.append(TextExtractionItem(
                        section_id=section_id,
                        section_title=title,
                        dimension=dimension,
                        finding=f"章节「{title}」第{i+1}段过长（{len(para)}字符），可能存在格式问题",
                        evidence=para[:200] + "...",
                    ))

        return items


# ============================================================
# 提取调度器
# ============================================================

class ExtractionDispatcher:
    """内容提取调度器 — Stage 3 核心入口

    根据 PreprocessingContext 中的模板匹配结果，调度数值/文本两个提取通道，
    合并输出 ExtractionOutput。
    """

    @staticmethod
    async def dispatch(
        sections: list[dict],
        preprocessing_ctx,  # PreprocessingContext
        llm_client=None,
    ) -> ExtractionOutput:
        """执行内容提取调度

        Args:
            sections: 解析出的章节列表（来自 Stage 2.5）
            preprocessing_ctx: 预处理上下文（来自 Stage 2）
            llm_client: LLM 客户端（None 则文本提取降级为规则模式）

        Returns:
            ExtractionOutput 统一输出
        """
        from .report_template import PreprocessingContext
        ctx: PreprocessingContext = preprocessing_ctx

        output = ExtractionOutput(
            template_id=ctx.template.template_id,
            report_type=ctx.report_type,
            fund_type=ctx.fund_type,
            data_section_ids=ctx.section_framework.get("data_sections", []),
            text_section_ids=ctx.section_framework.get("text_sections", []),
        )

        # 1. 匹配提取规则集
        rule_set = ExtractionRuleSetRegistry.match(
            template_id=ctx.template.template_id,
            fund_type=ctx.fund_type,
        )

        # 2. 数值提取通道
        if rule_set and rule_set.numerical_rules:
            logger.info(f"[ExtractionDispatcher] 数值提取: {len(rule_set.numerical_rules)} rules")
            extractor = NumericalExtractor(rule_set)
            output.numerical_results = extractor.extract(
                sections=sections,
                section_map=ctx.section_map,
            )
        else:
            logger.info(f"[ExtractionDispatcher] 无匹配数值提取规则集: template={ctx.template.template_id}, fund_type={ctx.fund_type}")

        # 3. 文本提取通道
        if output.text_section_ids:
            logger.info(f"[ExtractionDispatcher] 文本提取: {len(output.text_section_ids)} sections")
            text_extractor = TextExtractor(text_audit_scope=ctx.text_audit_scope)
            output.text_results = await text_extractor.extract(
                sections=sections,
                section_map=ctx.section_map,
                text_section_ids=output.text_section_ids,
                llm_client=llm_client,
            )

        # 4. 将数值提取失败信息写入 metadata
        if output.failed_checks:
            output.metadata["failed_numerical_checks"] = [
                {"rule_id": r.rule_id, "detail": r.detail}
                for r in output.failed_checks
            ]

        logger.info(
            f"[ExtractionDispatcher] 完成: "
            f"numerical={output.total_numerical_values} values ({len(output.failed_checks)} failed), "
            f"text={output.total_text_findings} findings"
        )

        return output


# ============================================================
# 默认提取规则集
# ============================================================

def _build_default_rule_sets() -> list[ExtractionRuleSet]:
    """构建默认提取规则集"""

    # ---- 年报通用规则集 ----
    annual_common = ExtractionRuleSet(
        rule_set_id="annual_common",
        template_id="annual",
        fund_type="",
        priority=0,
        numerical_rules=[
            # 资产负债表：资产 = 负债 + 净资产
            NumericalExtractionRule(
                rule_id="bs_equation",
                rule_name="资产负债表平衡",
                target_section="balance_sheet",
                patterns=[
                    r"资产\s*合计\s*([\d,\.]+)\s*.*?负债\s*合计\s*([\d,\.]+)\s*.*?净资产\s*合计\s*([\d,\.]+)",
                    r"资产总计\s*([\d,\.]+)\s*.*?负债合计\s*([\d,\.]+)\s*.*?所有者权益合计\s*([\d,\.]+)",
                ],
                field_names=["total_assets", "total_liabilities", "total_equity"],
                check_type="equation",
                check_config={
                    "left": ["total_assets"],
                    "right": ["total_liabilities", "total_equity"],
                    "tolerance": 0.01,
                },
            ),
            # 净值表现：期末份额净值
            NumericalExtractionRule(
                rule_id="nav_end",
                rule_name="期末份额净值",
                target_section="financial_indicators",
                patterns=[
                    r"期末基金份额净值\s*([\d,\.]+)",
                    r"期末.*?份额净值\s*([\d,\.]+)",
                ],
                field_names=["nav_per_unit_end"],
                check_type="none",
            ),
            # 份额变动：期初 + 申购 - 赎回 ≈ 期末
            NumericalExtractionRule(
                rule_id="unit_changes_equation",
                rule_name="份额变动钩稽",
                target_section="unit_changes",
                patterns=[
                    r"期初基金份额总额\s*([\d,\.]+)\s*.*?申购\s*([\d,\.]+)\s*.*?赎回\s*([\d,\.]+)\s*.*?期末基金份额总额\s*([\d,\.]+)",
                ],
                field_names=["period_start", "purchase", "redemption", "period_end"],
                check_type="none",  # 勾稽校验由 rules_engine 负责
            ),
            # 前十大重仓股：合计占比
            NumericalExtractionRule(
                rule_id="top10_ratio",
                rule_name="前十大重仓股占比",
                target_section="top10_holdings",
                patterns=[
                    r"占基金资产净值比例.*?([\d,\.]+)\s*%",
                    r"合计.*?([\d,\.]+)\s*%",
                ],
                field_names=["total_top10_ratio"],
                check_type="range",
                check_config={"field": "total_top10_ratio", "min": 0, "max": 80.0},
            ),
            # 本期利润
            NumericalExtractionRule(
                rule_id="period_profit",
                rule_name="本期利润",
                target_section="financial_indicators",
                patterns=[
                    r"本期利润\s*([\d,\.]+)",
                    r"本期已实现收益\s*([\d,\.]+)",
                ],
                field_names=["period_profit"],
                check_type="none",
            ),
        ],
        text_dimensions=["completeness", "compliance", "risk_disclosure"],
    )

    # ---- 季报通用规则集 ----
    quarterly_common = ExtractionRuleSet(
        rule_set_id="quarterly_common",
        template_id="quarterly",
        fund_type="",
        priority=0,
        numerical_rules=[
            # 季报仅需净值、份额变动和前十大
            NumericalExtractionRule(
                rule_id="q_nav_end",
                rule_name="期末份额净值",
                target_section="financial_indicators",
                patterns=[
                    r"期末基金份额净值\s*([\d,\.]+)",
                    r"期末.*?份额净值\s*([\d,\.]+)",
                ],
                field_names=["nav_per_unit_end"],
                check_type="none",
            ),
            NumericalExtractionRule(
                rule_id="q_unit_changes",
                rule_name="份额变动",
                target_section="unit_changes",
                patterns=[
                    r"期初基金份额总额\s*([\d,\.]+)\s*.*?申购\s*([\d,\.]+)\s*.*?赎回\s*([\d,\.]+)\s*.*?期末基金份额总额\s*([\d,\.]+)",
                ],
                field_names=["period_start", "purchase", "redemption", "period_end"],
                check_type="none",
            ),
            NumericalExtractionRule(
                rule_id="q_top10_ratio",
                rule_name="前十大重仓股占比",
                target_section="top10_holdings",
                patterns=[
                    r"占基金资产净值比例.*?([\d,\.]+)\s*%",
                    r"合计.*?([\d,\.]+)\s*%",
                ],
                field_names=["total_top10_ratio"],
                check_type="range",
                check_config={"field": "total_top10_ratio", "min": 0, "max": 80.0},
            ),
        ],
        text_dimensions=["completeness", "compliance"],
    )

    # ---- 半年报规则集（继承年报，减少规则） ----
    semi_common = ExtractionRuleSet(
        rule_set_id="semi_common",
        template_id="semi",
        fund_type="",
        priority=0,
        numerical_rules=[
            NumericalExtractionRule(
                rule_id="s_nav_end",
                rule_name="期末份额净值",
                target_section="financial_indicators",
                patterns=[
                    r"期末基金份额净值\s*([\d,\.]+)",
                ],
                field_names=["nav_per_unit_end"],
                check_type="none",
            ),
            NumericalExtractionRule(
                rule_id="s_unit_changes",
                rule_name="份额变动",
                target_section="unit_changes",
                patterns=[
                    r"期初基金份额总额\s*([\d,\.]+)\s*.*?申购\s*([\d,\.]+)\s*.*?赎回\s*([\d,\.]+)\s*.*?期末基金份额总额\s*([\d,\.]+)",
                ],
                field_names=["period_start", "purchase", "redemption", "period_end"],
                check_type="none",
            ),
        ],
        text_dimensions=["completeness", "compliance", "risk_disclosure"],
    )

    # ---- 年报-债券型基金专属 ----
    annual_bond = ExtractionRuleSet(
        rule_set_id="annual_bond",
        template_id="annual",
        fund_type="bond",
        priority=10,
        numerical_rules=[
            # 债券型基金额外检查：债券投资占比
            NumericalExtractionRule(
                rule_id="bond_ratio",
                rule_name="债券投资占比",
                target_section="portfolio",
                patterns=[
                    r"债券投资\s*([\d,\.]+)\s*.*?占基金资产净值比例\s*([\d,\.]+)\s*%",
                ],
                field_names=["bond_market_value", "bond_nav_ratio"],
                check_type="range",
                check_config={"field": "bond_nav_ratio", "min": 60, "max": 200},
            ),
        ],
        text_dimensions=["completeness", "compliance", "risk_disclosure", "format"],
    )

    # ---- 年报-指数/ETF 专属 ----
    annual_index = ExtractionRuleSet(
        rule_set_id="annual_index",
        template_id="annual",
        fund_type="index",
        priority=10,
        numerical_rules=[
            # ETF/指数基金：跟踪误差
            NumericalExtractionRule(
                rule_id="tracking_error",
                rule_name="跟踪误差",
                target_section="manager_report",
                patterns=[
                    r"跟踪误差\s*([\d,\.]+)\s*%",
                    r"年化跟踪误差\s*([\d,\.]+)\s*%",
                ],
                field_names=["tracking_error"],
                check_type="range",
                check_config={"field": "tracking_error", "min": 0, "max": 2.0},
            ),
        ],
        text_dimensions=["completeness", "compliance"],
    )

    return [annual_common, quarterly_common, semi_common, annual_bond, annual_index]


def _auto_register():
    """模块导入时自动注册默认规则集"""
    for rs in _build_default_rule_sets():
        ExtractionRuleSetRegistry.register(rs)


_auto_register()
