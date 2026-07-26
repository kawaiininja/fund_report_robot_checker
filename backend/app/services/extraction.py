"""
LLM 结构化数据提取服务 — 对应设计文档 §6.5 管道 Stage 2.5

从 PDF 文本中提取结构化业务数据，5 个子任务：
  Task 1: 报告分类识别
  Task 2: 主要财务指标
  Task 3: 前十大重仓股
  Task 4: 份额变动
  Task 5: 净值表现

依赖:
  - core/llm_client.py — LLM 调用
  - services/prompts/   — Prompt 模板
  - services/preprocessor.py — 章节切分结果
"""

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from ..core.llm_client import get_llm_client, LLMClient, LLMClientError
from .prompts import load_prompt

logger = logging.getLogger(__name__)


# ---- 数据模型 ----

@dataclass
class ExtractionResult:
    """LLM 提取结果"""
    task: str                          # task1_classify / task2_financial / ...
    success: bool = True
    data: dict | None = None           # 提取的结构化数据
    error: str | None = None           # 错误信息
    raw_content: str | None = None     # LLM 原始输出
    token_usage: dict = field(default_factory=dict)  # token 用量


@dataclass
class FullExtractionResult:
    """完整提取结果（5 个任务）"""
    classify: ExtractionResult | None = None
    financial: ExtractionResult | None = None
    top10: ExtractionResult | None = None
    shares: ExtractionResult | None = None
    nav_performance: ExtractionResult | None = None

    @property
    def all_results(self) -> list[ExtractionResult]:
        return [r for r in [self.classify, self.financial, self.top10, self.shares, self.nav_performance] if r]

    @property
    def success_count(self) -> int:
        return sum(1 for r in self.all_results if r.success)

    @property
    def total_tokens(self) -> int:
        return sum(r.token_usage.get("total_tokens", 0) for r in self.all_results)

    def to_parsed_structure_data(self) -> dict:
        """
        将提取结果转为写入 parsed_structure 的格式

        写入 report.parsed_structure["extracted_data"] 字段，
        与已有的 document_tree / content_html / raw_text 并列
        """
        data: dict[str, Any] = {}

        # Task 1: 报告分类
        if self.classify and self.classify.success and self.classify.data:
            data["report_info"] = self.classify.data

        # Task 2: 财务指标
        if self.financial and self.financial.success and self.financial.data:
            data["financial_indicators"] = self.financial.data.get("financial_indicators")

        # Task 3: 前十大重仓股
        if self.top10 and self.top10.success and self.top10.data:
            data["top10_stocks"] = self.top10.data.get("top10_stocks", [])
            data["total_top10_ratio"] = self.top10.data.get("total_top10_ratio")

        # Task 4: 份额变动
        if self.shares and self.shares.success and self.shares.data:
            data["share_changes"] = self.shares.data.get("share_changes")

        # Task 5: 净值表现
        if self.nav_performance and self.nav_performance.success and self.nav_performance.data:
            data["nav_performance"] = self.nav_performance.data.get("nav_performance")

        return data


# ---- 章节定位工具 ----

# 章节关键词 → Prompt 模板文件名 的映射
SECTION_MAPPING = {
    "task1_classify": {
        "prompt_file": "task1_classify.txt",
        "section_finders": [
            # 报告分类使用前几页文本，不依赖特定章节
        ],
        "content_selector": "first_pages",  # 特殊标记：使用前 N 页
        "max_chars": 6000,
    },
    "task2_financial": {
        "prompt_file": "task2_financial.txt",
        "section_finders": [
            lambda sections: _find_section_by_title(sections, ["3.1", "主要财务指标"]),
        ],
        "content_selector": "section",
        "max_chars": 4000,
    },
    "task3_top10": {
        "prompt_file": "task3_top10.txt",
        "section_finders": [
            lambda sections: _find_section_by_title(
                sections, ["5.3.1", "前十名股票投资明细", "前十名股票", "重仓股"]
            ),
        ],
        "content_selector": "section",
        "max_chars": 8000,
    },
    "task4_shares": {
        "prompt_file": "task4_shares.txt",
        "section_finders": [
            # 勿用裸 "6"：会误匹配 "4.6 报告期内..." 等小节
            lambda sections: _find_section_by_title(
                sections, ["§6", "开放式基金份额变动"]
            ),
        ],
        "content_selector": "section",
        "max_chars": 4000,
    },
    "task5_nav_performance": {
        "prompt_file": "task5_nav_performance.txt",
        "section_finders": [
            # 优先完整标题；勿仅用 "3.2"（会误匹配 "4.3.2"）
            lambda sections: _find_section_by_title(
                sections, ["3.2 基金净值表现", "基金净值表现"]
            ),
        ],
        "content_selector": "section",
        "max_chars": 8000,
    },
}


def _find_section_by_title(sections: list[dict], keywords: list[str]) -> dict | None:
    """根据关键词查找匹配的章节（按 keywords 优先级，取首次命中）。"""
    for kw in keywords:
        for sec in sections:
            title = sec.get("title", "") or ""
            if kw in title:
                return sec
    return None


def _strip_html_to_text(html: str) -> str:
    if not html:
        return ""
    text = re.sub(r"(?is)<script[^>]*>.*?</script>", " ", html)
    text = re.sub(r"(?is)<style[^>]*>.*?</style>", " ", text)
    text = re.sub(r"<br\s*/?>", "\n", text, flags=re.I)
    text = re.sub(r"</p>", "\n", text, flags=re.I)
    text = re.sub(r"</tr>", "\n", text, flags=re.I)
    text = re.sub(r"</(h[1-6]|div|li|table)>", "\n", text, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def enrich_sections_from_html(
    sections: list[dict],
    content_html: str | None,
) -> list[dict]:
    """
    DOCX 高保真路径下表格在 content_html，section.full_text 常为空/错位。
    用 data-node-id 截取 HTML 并回填为可给 LLM 的纯文本（含子章节）。
    """
    if not sections:
        return sections
    if not content_html:
        return sections

    from ..utils.filename_parser import extract_html_section

    enriched: list[dict] = []
    for i, sec in enumerate(sections):
        sec = dict(sec)
        level = int(sec.get("level") or 0)
        parts: list[str] = []
        sid = sec.get("id")
        if sid is not None:
            chunk = extract_html_section(content_html, str(sid))
            parts.append(_strip_html_to_text(chunk))
        # 合并更深层子章节（如 3.2 下的 3.2.1）
        for j in range(i + 1, len(sections)):
            child = sections[j]
            child_level = int(child.get("level") or 0)
            if child_level <= level:
                break
            cid = child.get("id")
            if cid is not None:
                chunk = extract_html_section(content_html, str(cid))
                parts.append(_strip_html_to_text(chunk))
            ft = (child.get("full_text") or "").strip()
            if ft and ft not in ("\u3000", "　"):
                parts.append(ft)
        merged = "\n".join(p for p in parts if p).strip()
        if merged:
            sec["full_text"] = merged
        enriched.append(sec)
    return enriched


def _extract_section_text(sections: list[dict], task_name: str, raw_text: str = "") -> str | None:
    """
    为指定任务提取对应的章节文本

    Returns:
        提取的文本，或 None（如果找不到对应章节）
    """
    mapping = SECTION_MAPPING.get(task_name)
    if not mapping:
        return None

    # 特殊处理：报告分类使用前几页
    if mapping["content_selector"] == "first_pages":
        # 使用原始文本的前 max_chars 个字符（约前 3 页）
        return raw_text[:mapping["max_chars"]] if raw_text else None

    # 按关键词查找章节
    for finder in mapping["section_finders"]:
        section = finder(sections)
        if section:
            text = (section.get("full_text") or "").strip()
            # 忽略全角空格占位
            if text and text not in ("\u3000", "　"):
                return text[:mapping["max_chars"]]

    return None


# ---- 核心 API ----

async def extract_structured_data(
    sections: list[dict],
    raw_text: str = "",
    *,
    tasks: list[str] | None = None,
    llm_client: LLMClient | None = None,
    report_type: str = "季报",
) -> FullExtractionResult:
    """
    从预处理后的章节中提取结构化数据

    Args:
        sections: preprocessor 输出的章节列表 (Stage4Output.sections 的 dict 形式)
        raw_text: PDF 原始文本（Task 1 使用前几页）
        tasks: 要执行的任务列表，None 表示全部执行
        llm_client: LLM 客户端，None 使用全局单例
        report_type: 报告类型（季报/半年报/年报），影响执行哪些任务

    Returns:
        FullExtractionResult 包含 5 个任务的提取结果
    """
    client = llm_client or get_llm_client()

    # 根据报告类型决定执行哪些任务
    if tasks is None:
        tasks = _get_tasks_for_report_type(report_type)

    result = FullExtractionResult()

    for task_name in tasks:
        extraction = await _run_single_task(client, task_name, sections, raw_text)
        _assign_result(result, task_name, extraction)

        status = "✓" if extraction.success else "✗"
        tokens = extraction.token_usage.get("total_tokens", 0)
        logger.info(f"  [{status}] {task_name}: "
                     f"{'成功' if extraction.success else extraction.error}, "
                     f"tokens={tokens}")

    return result


async def extract_single_task(
    task_name: str,
    section_text: str,
    *,
    llm_client: LLMClient | None = None,
    max_chars: int = 8000,
) -> ExtractionResult:
    """
    单任务提取（用于单独调用某个提取任务）

    Args:
        task_name: 任务名 (task1_classify / task2_financial / ...)
        section_text: 输入的章节文本
        llm_client: LLM 客户端
        max_chars: 最大输入字符数

    Returns:
        ExtractionResult
    """
    client = llm_client or get_llm_client()
    mapping = SECTION_MAPPING.get(task_name)
    if not mapping:
        return ExtractionResult(task=task_name, success=False, error=f"未知任务: {task_name}")

    content = section_text[:max_chars]
    return await _call_llm_for_task(client, task_name, content)


def _get_tasks_for_report_type(report_type: str) -> list[str]:
    """根据报告类型返回要执行的任务列表"""
    # 季报：所有 5 个任务
    # 半年报/年报：同样 5 个任务（后续可扩展更多任务）
    base_tasks = [
        "task1_classify",
        "task2_financial",
        "task3_top10",
        "task4_shares",
        "task5_nav_performance",
    ]
    return base_tasks


async def _run_single_task(
    client: LLMClient,
    task_name: str,
    sections: list[dict],
    raw_text: str,
) -> ExtractionResult:
    """执行单个提取任务"""
    # 1. 定位章节文本
    content = _extract_section_text(sections, task_name, raw_text)
    if not content:
        return ExtractionResult(
            task=task_name,
            success=False,
            error=f"未找到对应章节文本（任务: {task_name}）",
        )

    # 2. 调用 LLM
    return await _call_llm_for_task(client, task_name, content)


async def _call_llm_for_task(
    client: LLMClient,
    task_name: str,
    content: str,
) -> ExtractionResult:
    """调用 LLM 执行提取"""
    mapping = SECTION_MAPPING.get(task_name)
    if not mapping:
        return ExtractionResult(task=task_name, success=False, error=f"未知任务: {task_name}")

    try:
        # 加载 Prompt 模板
        prompt_template = load_prompt(mapping["prompt_file"])
        prompt = prompt_template.format(content=content)

        # 调用 LLM
        messages = [{"role": "user", "content": prompt}]

        # 结构化提取输出可能较长（前十/净值多期），固定给足输出预算，避免截断半截 JSON
        max_tokens = 4096

        response = await client.chat_json(
            messages,
            temperature=0.1,
            max_tokens=max_tokens,
            timeout=180.0,
        )

        return ExtractionResult(
            task=task_name,
            success=True,
            data=response["data"],
            raw_content=response.get("raw_content"),
            token_usage=response.get("usage", {}),
        )

    except LLMClientError as e:
        logger.error(f"LLM 提取失败 [{task_name}]: {e}")
        return ExtractionResult(
            task=task_name,
            success=False,
            error=str(e),
        )
    except Exception as e:
        logger.error(f"提取异常 [{task_name}]: {e}", exc_info=True)
        return ExtractionResult(
            task=task_name,
            success=False,
            error=f"内部错误: {str(e)}",
        )


def _assign_result(full: FullExtractionResult, task_name: str, result: ExtractionResult):
    """将单个任务结果赋值到 FullExtractionResult"""
    mapping = {
        "task1_classify": "classify",
        "task2_financial": "financial",
        "task3_top10": "top10",
        "task4_shares": "shares",
        "task5_nav_performance": "nav_performance",
    }
    attr = mapping.get(task_name)
    if attr:
        setattr(full, attr, result)


# ---- 辅助函数：数值解析 ----

def parse_numeric(value: Any) -> float | None:
    """将 LLM 输出的数值字段转为 float，支持千分位、百分号等格式"""
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return float(value)
    s = str(value).strip()
    if s in ("-", "—", "N/A", "null", "None", ""):
        return None
    # 去除千分位逗号
    s = s.replace(",", "").replace("，", "")
    # 去除百分号
    s = s.replace("%", "")
    try:
        return float(s)
    except ValueError:
        return None


def validate_extraction_data(data: dict) -> list[str]:
    """
    验证提取数据的完整性，返回警告列表

    检查：
    - 必需字段是否存在
    - 数值字段是否可解析
    - 勾稽关系是否满足
    """
    warnings = []

    # 检查财务指标
    fi = data.get("financial_indicators", {})
    if fi:
        for class_key in ["class_a", "class_c"]:
            class_data = fi.get(class_key)
            if class_data is None:
                warnings.append(f"缺少 {class_key} 财务指标数据")
                continue
            for field_name in ["realized_income", "profit", "nav_end", "nav_per_share_end"]:
                val = class_data.get(field_name)
                if val is None:
                    warnings.append(f"financial_indicators.{class_key}.{field_name} 为空")

    # 检查前十大重仓股
    top10 = data.get("top10_stocks", [])
    if top10:
        if len(top10) < 10:
            warnings.append(f"前十大重仓股仅提取 {len(top10)} 只（预期 10 只）")
        total_ratio = 0.0
        for stock in top10:
            ratio = parse_numeric(stock.get("nav_ratio"))
            if ratio is not None:
                total_ratio += ratio
        # 如果 total_top10_ratio 未提供，用计算值补充
        if not data.get("total_top10_ratio") and total_ratio > 0:
            data["total_top10_ratio"] = round(total_ratio, 2)

    # 检查份额变动
    sc = data.get("share_changes", {})
    if sc:
        for class_key in ["class_a", "class_c"]:
            class_data = sc.get(class_key)
            if class_data is None:
                continue
            opening = parse_numeric(class_data.get("opening_shares"))
            subscription = parse_numeric(class_data.get("subscription_shares"))
            redemption = parse_numeric(class_data.get("redemption_shares"))
            closing = parse_numeric(class_data.get("closing_shares"))
            # 勾稽校验: 期初 + 申购 - 赎回 + 拆分变动 = 期末
            if all(v is not None for v in [opening, subscription, redemption, closing]):
                split_changes = parse_numeric(class_data.get("split_changes")) or 0
                expected_closing = opening + subscription - redemption + split_changes
                if abs(expected_closing - closing) > abs(closing) * 0.001 + 1:
                    warnings.append(
                        f"share_changes.{class_key} 勾稽不平: "
                        f"期初({opening}) + 申购({subscription}) - 赎回({redemption}) "
                        f"+ 拆分({split_changes}) = {expected_closing:.2f}, "
                        f"但期末 = {closing:.2f}"
                    )

    return warnings
