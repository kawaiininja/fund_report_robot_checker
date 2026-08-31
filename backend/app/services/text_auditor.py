"""
文字类 AI 审核服务 — 独立于规则引擎的文字内容语义审核

与 rules_engine.py 的关系：
  - rules_engine.py: 数据类校验（数值钩稽、跨表平衡、跨期连续性）
  - text_auditor.py: 文字类审核（披露合规、表述规范、风险提示完整性）

文字类审核场景：
  1. 法定披露完整性（是否遗漏必须披露的信息）
  2. 文字表述合规性（是否使用了禁用词、不当表述）
  3. 风险提示充分性（风险提示是否覆盖要求的风险类别）
  4. 格式规范性（标题层级、编号连续性、标点使用）
  5. 语义一致性（不同章节对同一事项的描述是否矛盾）

设计原则：
  - 按章节分批送审，控制 LLM 上下文长度
  - 结果产出 IssueCandidate，与规则引擎统一格式
  - 可选执行，LLM_API_KEY 未配置时跳过
  - 快照驱动：审核维度/禁用词/章节要求/prompt 片段/执行参数全部来自
    调用方传入的 TextAuditSnapshot；一次审核内所有章节与交叉审核共用
    同一快照，本模块不再读取任何硬编码常量或配置表
"""

import asyncio
import logging
import re
from dataclasses import replace

from ..core.config import settings
from ..core.llm_client import get_llm_client, LLMClient, LLMClientError
from .memory_service import load_memory_block
from .prompt_assembler import (
    TextAuditSnapshot,
    build_checklist_section_prompt,
    build_cross_check_prompt,
)
from .text_banned_word_hits import iter_banned_word_hits
from .text_quote_gate import QUOTE_MIN_CHARS, normalize_quote_text

logger = logging.getLogger(__name__)


# ---- exec_params 缺键兜底（快照由 config service 保证完整，此处仅防御） ----

_DEFAULT_SECTION_MAX_CHARS = 6000
_DEFAULT_SECTION_TIMEOUT_SEC = 120.0
_DEFAULT_LLM_CALL_TIMEOUT_SEC = 60.0
_DEFAULT_SECTION_MAX_RETRIES = 1
_DEFAULT_CROSS_CHECK_MAX_SECTIONS = 10
_DEFAULT_CROSS_CHECK_EXCERPT_CHARS = 500

_VALID_SEVERITIES = ("danger", "warning", "info")


def parse_checklist_items(raw_items: list[dict], allowed_codes: set[str]) -> list[dict]:
    """解析 LLM 返回的清单项，仅保留 violated=true 且在允许 code 集合内的项。

    返回的 dict 包含：rule_code, quote, confidence, severity（默认为 warning）。
    """
    results: list[dict] = []
    for item in raw_items or []:
        code = item.get("code")
        if not item.get("violated"):
            continue
        if code not in allowed_codes:
            continue

        confidence = item.get("confidence", 0.8)
        try:
            confidence = float(confidence)
            confidence = max(0.0, min(1.0, confidence))
        except (ValueError, TypeError):
            confidence = 0.8

        results.append(
            {
                "rule_code": code,
                "quote": (item.get("quote") or "").strip(),
                "confidence": confidence,
                "severity": item.get("severity", "warning"),
            }
        )
    return results


async def run_text_audit(
    sections: list[dict],
    extracted_data: dict | None = None,
    *,
    snapshot: TextAuditSnapshot,
    dimensions: list[str] | None = None,
    llm_client: LLMClient | None = None,
) -> list[dict]:
    """
    执行文字类 AI 审核

    Args:
        sections: 章节列表（StructuredSection 的 dict 形式）
        extracted_data: LLM 提取的结构化数据（辅助审核）
        snapshot: 文字审核配置快照；本次审核所有章节 + 交叉审核共用
        dimensions: 审核维度过滤；None/空 表示快照内全部启用维度，
            显式给出时章节审核 prompt 仅包含这些维度
        llm_client: LLM 客户端

    Returns:
        问题列表，每个元素包含：
        {
            "rule_code": str,
            "severity": str,
            "section_id": str,
            "title": str,
            "description": str,
            "dimension": str,
            "confidence": float,  # 0-1，低于阈值的由pipeline降级
        }
    """
    from .rules_engine import IssueCandidate

    all_issues: list[IssueCandidate] = []
    _section_retry_count = 0

    # ---- 1. 确定性禁用词正则扫描（不经过章节 LLM） ----
    for section in sections:
        section_id = section.get("id", "")
        full_text = section.get("full_text", "")

        if not full_text or len(full_text.strip()) < 50:
            continue  # 跳过空章节或极短章节

        if not snapshot.banned_words:
            continue

        normalized_text = normalize_quote_text(full_text)
        banned_hits = iter_banned_word_hits(
            normalized_text,
            full_text,
            tuple(snapshot.banned_words),
        )
        for hit in banned_hits:
            candidate = IssueCandidate(
                rule_code=hit["rule_code"],
                severity=hit["severity"],
                section_id=section_id,
                title=hit["title"],
                description=hit["description"],
            )
            candidate._dimension = hit.get("dimension", "text_compliance")
            all_issues.append(candidate)

    # ---- 2. LLM 章节审核与交叉一致性审核 ----
    if settings.LLM_API_KEY:
        client = llm_client or get_llm_client()

        # 维度过滤：显式给出 dimensions 时，章节审核 prompt 仅含请求的维度
        # （交叉审核 prompt 不含维度列表，仍用原快照）
        if dimensions:
            requested = set(dimensions)
            section_snapshot = replace(
                snapshot,
                dimensions=tuple(d for d in snapshot.dimensions if d.code in requested),
            )
        else:
            section_snapshot = snapshot

        exec_params = snapshot.exec_params
        section_max_chars = int(exec_params.get("section_max_chars", _DEFAULT_SECTION_MAX_CHARS))
        section_timeout_sec = float(exec_params.get("section_timeout_sec", _DEFAULT_SECTION_TIMEOUT_SEC))
        llm_call_timeout_sec = float(exec_params.get("llm_call_timeout_sec", _DEFAULT_LLM_CALL_TIMEOUT_SEC))
        section_max_retries = int(exec_params.get("section_max_retries", _DEFAULT_SECTION_MAX_RETRIES))

        # 逐章节审核（含重试）
        for section in sections:
            section_id = section.get("id", "")
            section_title = section.get("title", "")
            full_text = section.get("full_text", "")

            if not full_text or len(full_text.strip()) < 50:
                continue  # 跳过空章节或极短章节

            # 重试循环
            for attempt in range(1 + section_max_retries):
                try:
                    section_issues = await asyncio.wait_for(
                        _audit_single_section(
                            client, section_id, section_title, full_text,
                            extracted_data,
                            snapshot=section_snapshot,
                            max_chars=section_max_chars,
                            llm_timeout_sec=llm_call_timeout_sec,
                        ),
                        timeout=section_timeout_sec,
                    )
                    all_issues.extend(section_issues)
                    break  # 成功则跳出重试循环
                except asyncio.TimeoutError:
                    if attempt < section_max_retries:
                        _section_retry_count += 1
                        logger.warning(f"文字审核超时 section={section_id}，第{attempt+1}次重试")
                        continue
                    logger.error(f"文字审核超时 section={section_id}，已达最大重试次数，跳过")
                except LLMClientError as e:
                    if attempt < section_max_retries and e.status_code in (429, 500, 502, 503):
                        _section_retry_count += 1
                        wait = e.retry_after or 2.0
                        logger.warning(f"文字审核LLM错误 section={section_id} status={e.status_code}，等待{wait}s后重试")
                        await asyncio.sleep(wait)
                        continue
                    logger.error(f"文字审核异常 section={section_id}: {e}")
                    break
                except Exception as e:
                    logger.error(f"文字审核异常 section={section_id}: {e}", exc_info=True)
                    break

        # 全文交叉一致性审核（如果有多章节）
        if len(sections) > 1:
            try:
                cross_issues = await asyncio.wait_for(
                    _audit_cross_section_consistency(
                        client, sections, extracted_data, snapshot=snapshot,
                    ),
                    timeout=section_timeout_sec,
                )
                all_issues.extend(cross_issues)
            except asyncio.TimeoutError:
                logger.error("交叉一致性审核超时，跳过")
            except Exception as e:
                logger.error(f"交叉审核异常: {e}", exc_info=True)
    else:
        logger.info("LLM_API_KEY 未配置，跳过文字类 AI 审核的 LLM 章节审核与交叉审核")

    # 转为 dict 输出（含 confidence 字段）
    result = []
    for issue in all_issues:
        # 从 description 末尾提取 confidence（如果有的话）
        confidence = 0.8  # 默认置信度
        desc = issue.description or ""
        conf_match = re.search(r"\[置信度[：:]\s*([\d.]+)\]", desc)
        if conf_match:
            try:
                confidence = float(conf_match.group(1))
                # 从 description 中移除置信度标记
                desc = desc[:conf_match.start()].strip()
            except ValueError:
                pass

        result.append({
            "rule_code": issue.rule_code,
            "severity": issue.severity,
            "section_id": issue.section_id,
            "title": issue.title,
            "description": desc,
            "dimension": getattr(issue, "_dimension", "text_compliance"),
            "confidence": confidence,
            "l_rule_description": getattr(issue, "l_rule_description", None),
        })

    if _section_retry_count > 0:
        logger.info(f"文字审核共重试 {_section_retry_count} 次章节调用")

    logger.info(f"文字类 AI 审核完成: {len(result)} 个问题")
    return result


async def _audit_single_section(
    client: LLMClient,
    section_id: str,
    section_title: str,
    full_text: str,
    extracted_data: dict | None,
    *,
    snapshot: TextAuditSnapshot,
    max_chars: int,
    llm_timeout_sec: float,
) -> list:
    """按章节清单审核单个章节。"""
    from .rules_engine import IssueCandidate

    matched = [r for r in snapshot.section_requirements if r.code == section_id]
    if not matched:
        # 无匹配清单项：跳过本章 LLM，禁用词命中已在前面处理
        return []

    # 截断过长文本
    truncated_text = full_text[:max_chars]
    if len(full_text) > max_chars:
        truncated_text += "\n...[已截断]"

    prompt = build_checklist_section_prompt(
        snapshot, section_id, section_title, truncated_text
    )

    try:
        input_tokens = LLMClient.estimate_tokens(prompt)
        max_tokens = min(2048, max(512, input_tokens // 3))

        memory_block = load_memory_block("text_audit")
        messages = ([{"role": "system", "content": memory_block}] if memory_block else []) + [
            {"role": "user", "content": prompt}
        ]
        response = await client.chat_json(
            messages,
            temperature=0.1,
            max_tokens=max_tokens,
            timeout=llm_timeout_sec,
        )

        data = response.get("data", {})
        if not data:
            return []

        allowed_codes = {r.code for r in matched}
        req_map = {r.code: r for r in matched}
        parsed_items = parse_checklist_items(data.get("items", []), allowed_codes)
        results = []

        for item in parsed_items:
            code = item["rule_code"]
            req = req_map[code]
            quote = item.get("quote", "")
            confidence = item.get("confidence", 0.8)

            description = req.content
            if quote:
                description += f"\n原文引用: {quote}"
            description += f" [置信度: {confidence:.2f}]"

            candidate = IssueCandidate(
                rule_code=code,
                severity=item.get("severity", "warning"),
                section_id=section_id,
                title=req.name,
                description=description,
                l_rule_description=req.content,
            )
            candidate._dimension = "text_compliance"
            results.append(candidate)

        return results

    except LLMClientError as e:
        logger.warning(f"文字审核 LLM 调用失败 section={section_id}: {e}")
        return []
    except Exception as e:
        logger.error(f"文字审核异常 section={section_id}: {e}", exc_info=True)
        return []


async def _audit_cross_section_consistency(
    client: LLMClient,
    sections: list[dict],
    extracted_data: dict | None,
    *,
    snapshot: TextAuditSnapshot,
) -> list:
    """全文交叉一致性审核"""
    from .rules_engine import IssueCandidate

    exec_params = snapshot.exec_params
    max_sections = int(exec_params.get(
        "cross_check_max_sections", _DEFAULT_CROSS_CHECK_MAX_SECTIONS))
    excerpt_chars = int(exec_params.get(
        "cross_check_excerpt_chars", _DEFAULT_CROSS_CHECK_EXCERPT_CHARS))
    llm_timeout_sec = float(exec_params.get(
        "llm_call_timeout_sec", _DEFAULT_LLM_CALL_TIMEOUT_SEC))

    # 提取各章节摘要
    section_summaries = []
    for sec in sections[:max_sections]:
        title = sec.get("title", "")
        text = sec.get("full_text", "")[:excerpt_chars]
        if text:
            section_summaries.append(f"【{title}】{text}")

    if len(section_summaries) < 2:
        return []

    prompt = build_cross_check_prompt(snapshot, chr(10).join(section_summaries))

    try:
        input_tokens = LLMClient.estimate_tokens(prompt)
        max_tokens = min(1024, max(256, input_tokens // 4))

        memory_block = load_memory_block("text_audit")
        messages = ([{"role": "system", "content": memory_block}] if memory_block else []) + [
            {"role": "user", "content": prompt}
        ]
        response = await client.chat_json(
            messages,
            temperature=0.1,
            max_tokens=max_tokens,
            timeout=llm_timeout_sec,
        )

        data = response.get("data", {})
        if not data:
            return []

        results = []
        for issue in data.get("issues", []):
            quote = (issue.get("quote") or "").strip()
            if len(normalize_quote_text(quote)) < QUOTE_MIN_CHARS:
                continue

            section_ids = issue.get("sections", [])
            primary_section = section_ids[0] if section_ids else "sec1"

            severity = issue.get("severity", "warning")
            if severity not in _VALID_SEVERITIES:
                severity = "warning"

            # 交叉审核 code 固定为 TEXT-CROSS-001；出现未知 code 则丢弃
            code = issue.get("code")
            if code and code != "TEXT-CROSS-001":
                continue

            description = issue.get("description", "")
            description += f"\n原文引用: {quote}"

            results.append(IssueCandidate(
                rule_code="TEXT-CROSS-001",
                severity=severity,
                section_id=primary_section,
                title=issue.get("title", "跨章节表述不一致"),
                description=description,
            ))

        return results

    except Exception as e:
        logger.error(f"交叉一致性审核异常: {e}", exc_info=True)
        return []
