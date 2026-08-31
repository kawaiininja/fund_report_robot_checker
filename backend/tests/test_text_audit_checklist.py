"""Task 8: 章节清单是/否 + L 使用清单 content.

- parse_checklist_items 纯函数：只保留 violated=true 且 code 在白名单内的项
- build_checklist_section_prompt：按 section_requirements 渲染清单，不再自由发现
- run_text_audit：无匹配 section_requirement 的章节跳过 LLM；有匹配时按清单返回 issue
"""

import pytest

from app.services import text_auditor
from app.services.prompt_assembler import (
    DimensionItem,
    SectionRequirementItem,
    TextAuditSnapshot,
    build_checklist_section_prompt,
)
from app.services.text_auditor import parse_checklist_items, run_text_audit


class FakeLLMClient:
    """记录 prompt 的假 LLM 客户端，固定返回给定 data。"""

    def __init__(self, data: dict | None = None):
        self._data = data if data is not None else {"items": []}
        self.prompts: list[str] = []

    async def chat_json(self, messages, *, temperature, max_tokens, timeout):
        self.prompts.append(messages[-1]["content"])
        return {"data": self._data}


def _snapshot(
    *,
    section_requirements: tuple[SectionRequirementItem, ...] = (),
    dimensions: tuple[DimensionItem, ...] = (),
    banned_words: tuple = (),
) -> TextAuditSnapshot:
    return TextAuditSnapshot(
        report_type="",
        revision=1,
        dimensions=dimensions,
        section_requirements=section_requirements,
        banned_words=banned_words,
        prompt_segments={},
        exec_params={},
    )


def _section(section_id: str = "sec1") -> dict:
    return {
        "id": section_id,
        "title": f"章节{section_id}",
        "full_text": "正文内容。" * 20,
    }


@pytest.fixture
def llm_api_key(monkeypatch):
    monkeypatch.setattr(text_auditor.settings, "LLM_API_KEY", "test-key")


# ---- parse_checklist_items 纯函数（brief  verbatim） ----


def test_unknown_code_dropped():
    out = parse_checklist_items(
        [
            {
                "code": "sec4-risk",
                "violated": True,
                "quote": "风险提示见本节" * 2,
                "confidence": 0.9,
            },
            {
                "code": "not-in-list",
                "violated": True,
                "quote": "风险提示见本节" * 2,
                "confidence": 0.9,
            },
        ],
        {"sec4-risk"},
    )
    assert [x["rule_code"] for x in out] == ["sec4-risk"]


def test_false_violated_not_emitted():
    out = parse_checklist_items(
        [
            {
                "code": "sec4-risk",
                "violated": False,
                "quote": "xxxxxxxx",
                "confidence": 1,
            }
        ],
        {"sec4-risk"},
    )
    assert out == []


# ---- build_checklist_section_prompt ----


def test_checklist_prompt_contains_requirement_content_and_violated_schema():
    snapshot = _snapshot(
        section_requirements=(
            SectionRequirementItem("sec4-risk", "风险提示", "必须披露市场风险、信用风险", 1),
        ),
    )
    prompt = build_checklist_section_prompt(snapshot, "sec4-risk", "风险", "正文")
    assert "列出本章所有问题" not in prompt
    assert "必须披露市场风险、信用风险" in prompt
    assert '"violated"' in prompt


def test_checklist_prompt_does_not_list_dimensions():
    snapshot = _snapshot(
        dimensions=(
            DimensionItem("text_compliance", "文字表述合规性", "检查禁用词", "warning", 1),
        ),
        section_requirements=(
            SectionRequirementItem("sec1", "重要提示", "必须包含风险提示", 1),
        ),
    )
    prompt = build_checklist_section_prompt(snapshot, "sec1", "重要提示", "正文")
    assert "文字表述合规性" not in prompt
    assert "检查禁用词" not in prompt
    assert "必须包含风险提示" in prompt


# ---- run_text_audit 清单行为 ----


@pytest.mark.asyncio
async def test_section_without_requirement_skips_chapter_llm(llm_api_key):
    snapshot = _snapshot(dimensions=())
    client = FakeLLMClient()

    issues = await run_text_audit(
        sections=[_section("sec-no-match")],
        snapshot=snapshot,
        llm_client=client,
    )

    assert issues == []
    assert client.prompts == []


@pytest.mark.asyncio
async def test_checklist_item_becomes_issue_with_rule_code_and_quote(llm_api_key):
    req = SectionRequirementItem("sec4-risk", "风险提示", "必须披露市场风险", 1)
    snapshot = _snapshot(section_requirements=(req,))
    quote = "本基金投资于证券市场，受宏观经济影响"
    client = FakeLLMClient(
        {
            "items": [
                {
                    "code": "sec4-risk",
                    "violated": True,
                    "quote": quote,
                    "confidence": 0.92,
                }
            ]
        }
    )

    issues = await run_text_audit(
        sections=[_section("sec4-risk")],
        snapshot=snapshot,
        llm_client=client,
    )

    assert len(issues) == 1
    assert issues[0]["rule_code"] == "sec4-risk"
    assert issues[0]["title"] == "风险提示"
    assert quote in issues[0]["description"]
    assert issues[0]["l_rule_description"] == "必须披露市场风险"
    assert issues[0]["confidence"] == 0.92


@pytest.mark.asyncio
async def test_checklist_unknown_code_dropped(llm_api_key):
    snapshot = _snapshot(
        section_requirements=(
            SectionRequirementItem("sec4-risk", "风险提示", "必须披露市场风险", 1),
        ),
    )
    client = FakeLLMClient(
        {
            "items": [
                {
                    "code": "sec4-risk",
                    "violated": True,
                    "quote": "本基金投资于证券市场，受宏观经济影响",
                    "confidence": 0.9,
                },
                {
                    "code": "other-code",
                    "violated": True,
                    "quote": "其他内容" * 5,
                    "confidence": 0.9,
                },
            ]
        }
    )

    issues = await run_text_audit(
        sections=[_section("sec4-risk")],
        snapshot=snapshot,
        llm_client=client,
    )

    assert [i["rule_code"] for i in issues] == ["sec4-risk"]


@pytest.mark.asyncio
async def test_checklist_invalid_severity_normalizes_to_warning(llm_api_key):
    """LLM 返回无效 severity 时，清单项 issue 统一降级为 warning。"""
    snapshot = _snapshot(
        section_requirements=(
            SectionRequirementItem("sec4-risk", "风险提示", "必须披露市场风险", 1),
        ),
    )
    client = FakeLLMClient(
        {
            "items": [
                {
                    "code": "sec4-risk",
                    "violated": True,
                    "quote": "本基金投资于证券市场，受宏观经济影响",
                    "confidence": 0.9,
                    "severity": "critical",
                },
            ]
        }
    )

    issues = await run_text_audit(
        sections=[_section("sec4-risk")],
        snapshot=snapshot,
        llm_client=client,
    )

    assert len(issues) == 1
    assert issues[0]["severity"] == "warning"


@pytest.mark.asyncio
async def test_cross_check_issue_requires_quote_and_fixed_code(llm_api_key):
    """交叉审核 issue 必须有 quote，rule_code 固定为 TEXT-CROSS-001。"""
    snapshot = _snapshot()
    client = FakeLLMClient(
        {
            "issues": [
                {
                    "title": "前后不一致",
                    "description": "摘要与正文矛盾",
                    "sections": ["sec1", "sec2"],
                    "quote": "本基金为股票型基金，业绩比较基准为债券指数",
                }
            ]
        }
    )

    issues = await run_text_audit(
        sections=[_section("sec1"), _section("sec2")],
        snapshot=snapshot,
        llm_client=client,
    )

    assert len(issues) == 1
    assert issues[0]["rule_code"] == "TEXT-CROSS-001"
    assert "本基金为股票型基金" in issues[0]["description"]
