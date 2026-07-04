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
        text_results:      文本提取结果列表
        text_section_ids:  文字类章节 ID 列表（已匹配）
        metadata:          扩展元数据
    """
    template_id: str
    report_type: str
    fund_type: str = ""
    text_results: list[TextExtractionItem] = field(default_factory=list)
    text_section_ids: list[str] = field(default_factory=list)
    metadata: dict = field(default_factory=dict)

    @property
    def total_text_findings(self) -> int:
        """文本发现总条数"""
        return len(self.text_results)



    def to_dict(self) -> dict:
        """序列化为字典（供写入 parsed_structure）"""
        return {
            "template_id": self.template_id,
            "report_type": self.report_type,
            "fund_type": self.fund_type,
            "text_section_ids": self.text_section_ids,
            "text_summary": {
                "total_findings": self.total_text_findings,
                "by_dimension": self._findings_by_dimension(),
            },
        }

    def _findings_by_dimension(self) -> dict[str, int]:
        """按维度统计文本发现"""
        counts: dict[str, int] = {}
        for item in self.text_results:
            counts[item.dimension] = counts.get(item.dimension, 0) + 1
        return counts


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
            text_section_ids=ctx.section_framework.get("text_sections", []),
        )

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

        logger.info(
            f"[ExtractionDispatcher] 完成: "
            f"text={output.total_text_findings} findings"
        )

        return output


