"""Phase 1a Task 2：独立禁用词扫描、来源映射与通道 L 绕过测试。

- run_banned_word_scan 为确定性扫描（零 LLM），携带 quote 与高亮偏移；
- normalize_with_map 自 text_banned_word_hits 提升到 text_quote_gate 共享；
- run_text_audit 不再自行扫禁用词（原快照禁用词用例迁入本文件）；
- 通道 L 在配额截断与熔断路径上无条件绕过 banned_word 候选。
"""

from types import SimpleNamespace

import pytest

from app.services import banned_word_service, channel_l_runtime, text_auditor
from app.services.banned_word_service import run_banned_word_scan
from app.services.prompt_assembler import (
    BannedWordItem,
    DimensionItem,
    SectionRequirementItem,
    TextAuditSnapshot,
)
from app.services.rule_models import IssueCandidate
from app.services.text_auditor import run_text_audit
from app.services.text_quote_gate import normalize_with_map


def test_normalize_with_map_preserves_original_offsets():
    normalized, mapping = normalize_with_map("本基金\n  力争稳健收益")
    assert normalized == "本基金 力争稳健收益"
    assert mapping[0] == 0
    assert "本基金\n  力争稳健收益"[mapping[3]].isspace()
    assert "本基金\n  力争稳健收益"[mapping[4]] == "力"


def test_banned_word_scan_is_deterministic_and_carries_highlight():
    words = (SimpleNamespace(code="保本", name="保本", content="不得承诺保本"),)
    sections = [{
        "id": "sec_3",
        "title": "管理人报告",
        "full_text": "本基金力争为投资者实现稳健保本收益的目标，但任何收益均不构成承诺。基金管理人提醒投资者，过往业绩不预示未来表现，投资需谨慎。",
    }]
    first = run_banned_word_scan(sections, banned_words=words)
    second = run_banned_word_scan(sections, banned_words=words)
    assert len(first) == 1
    assert first[0].issue_source == "banned_word"
    assert first[0].element_type == "text"
    assert first[0].node_id == "sec_3"
    assert first[0].quote == second[0].quote
    assert "保本" in first[0].quote
    assert len(first[0].quote) >= 8
    assert first[0].highlight_pos["type"] == "text"
    assert first[0].highlight_pos["nodeId"] == "sec_3"
    assert "置信度" not in first[0].description


def test_banned_word_offsets_roundtrip_through_whitespace_heavy_source():
    full_text = (
        "本基金力争为投资者实现稳健\n  保本收益的目标，但任何收益均不构成承诺。"
        "基金管理人提醒投资者，过往业绩不预示未来表现，投资需谨慎。"
    )
    words = (SimpleNamespace(code="保本", name="保本", content="不得承诺保本"),)

    candidate = run_banned_word_scan(
        [{"id": "sec_offsets", "full_text": full_text}], banned_words=words,
    )[0]

    start = candidate.highlight_pos["startOffset"]
    end = candidate.highlight_pos["endOffset"]
    assert full_text[start:end] == candidate.quote
    assert "保本" in full_text[start:end]


def test_banned_word_offset_guard_failure_omits_offsets(monkeypatch):
    full_text = (
        "本基金力争为投资者实现稳健\n  保本收益的目标，但任何收益均不构成承诺。"
        "基金管理人提醒投资者，过往业绩不预示未来表现，投资需谨慎。"
    )
    normalized, _ = normalize_with_map(full_text)
    monkeypatch.setattr(
        banned_word_service, "normalize_with_map", lambda _text: (normalized, [0]),
    )
    words = (SimpleNamespace(code="保本", name="保本", content="不得承诺保本"),)

    candidate = run_banned_word_scan(
        [{"id": "sec_offsets", "full_text": full_text}], banned_words=words,
    )[0]

    assert candidate.quote
    assert "startOffset" not in candidate.highlight_pos
    assert "endOffset" not in candidate.highlight_pos


@pytest.mark.parametrize("prefix_length,expected_count", [(47, 0), (48, 1)])
def test_banned_word_scan_enforces_fifty_character_boundary(prefix_length, expected_count):
    words = (SimpleNamespace(code="保本", name="保本", content="不得承诺保本"),)
    full_text = "长" * prefix_length + "保本"
    assert len(full_text.strip()) in (49, 50)

    candidates = run_banned_word_scan(
        [{"id": "sec_length", "full_text": full_text}], banned_words=words,
    )

    assert len(candidates) == expected_count


# ---- 迁移自 test_text_auditor_snapshot.py 的禁用词用例 ----


class FakeLLMClient:
    """记录 prompt 的假 LLM 客户端，固定返回给定 data。"""

    def __init__(self, data: dict | None = None):
        self._data = data if data is not None else {"items": []}
        self.prompts: list[str] = []

    async def chat_json(self, messages, *, temperature, max_tokens, timeout):
        self.prompts.append(messages[-1]["content"])
        return {"data": self._data}


def _snapshot_with_banned_words() -> TextAuditSnapshot:
    return TextAuditSnapshot(
        report_type="",
        revision=0,
        dimensions=(
            DimensionItem(
                "text_compliance", "文字表述合规性",
                "检查是否使用了禁用词、绝对化表述或不当用语", "warning", 1,
            ),
        ),
        section_requirements=(
            SectionRequirementItem("sec1", "章节一", "sec1 必须披露内容", 1),
        ),
        banned_words=(
            BannedWordItem("保本", "保本", "暗示保本保收益，禁止使用", 1),
        ),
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


async def test_checklist_prompt_does_not_contain_configured_banned_word(llm_api_key):
    """（迁移自快照测试）快照中配置的禁用词不出现在章节审核 prompt 中。"""
    client = FakeLLMClient()

    issues = await run_text_audit(
        sections=[_section()],
        snapshot=_snapshot_with_banned_words(),
        llm_client=client,
    )

    assert issues == []
    assert len(client.prompts) == 1
    assert "保本" not in client.prompts[0]
    assert "暗示保本保收益" not in client.prompts[0]


async def test_run_text_audit_no_longer_scans_banned_words(llm_api_key):
    """（迁移自快照测试）run_text_audit 不再产出确定性禁用词命中。"""
    client = FakeLLMClient()

    issues = await run_text_audit(
        sections=[{
            "id": "sec1",
            "title": "重要提示",
            "full_text": "本产品保本保收益，投资有风险。" * 5,
        }],
        snapshot=_snapshot_with_banned_words(),
        llm_client=client,
    )

    assert issues == []


async def test_run_text_audit_no_banned_word_hits_when_llm_key_missing(monkeypatch):
    """（迁移自快照测试）LLM_API_KEY 缺失时 run_text_audit 也不再生效禁用词扫描。"""
    monkeypatch.setattr(text_auditor.settings, "LLM_API_KEY", "")

    issues = await run_text_audit(
        sections=[{
            "id": "sec1",
            "title": "重要提示",
            "full_text": "本产品保本保收益，投资有风险。" * 5,
        }],
        snapshot=_snapshot_with_banned_words(),
    )

    assert issues == []


# ---- 通道 L：banned_word 无条件绕过 ----


class _FilterSkillVersion:
    """run_filter_for_pipeline 所需的最小技能版本桩（无 DB 台账）。"""

    def __init__(self, max_candidates: int = 1):
        self.config = {"scope": {"max_candidates": max_candidates}}


def _banned_word_candidate() -> IssueCandidate:
    return IssueCandidate(
        rule_code="保本",
        severity="danger",
        section_id="sec1",
        title="禁用词：保本",
        description="命中禁用词「保本」\n原文引用: 本产品保本保收益",
        issue_source="banned_word",
        element_type="text",
        quote="本产品保本保收益",
    )


def _c_candidate() -> IssueCandidate:
    return IssueCandidate(
        rule_code="TEXT-DIS-sec1",
        severity="warning",
        section_id="sec1",
        title="文字问题",
        description="描述\n原文引用: 包含一段合法引用文本",
        issue_source="ai_audit",
    )


async def test_run_filter_for_pipeline_banned_word_bypasses_quota_and_circuit_open(monkeypatch):
    """max_candidates=1：banned_word 不挤占通道 C 配额；熔断打开时不标 unreviewed。"""
    monkeypatch.setattr(channel_l_runtime.settings, "LLM_API_KEY", "test-key")
    breaker = SimpleNamespace(allow=lambda: True)
    monkeypatch.setattr(channel_l_runtime, "get_audit_breaker", lambda: breaker)

    async def fake_review(**kwargs):
        return {"confirmed": True, "reasoning": "成立", "confidence": 0.9}

    version = _FilterSkillVersion(max_candidates=1)
    # word.code 恰与既有规则码同名的场景：无绕过时 banned_word 会先占配额再被回调
    rule_map = {"保本": SimpleNamespace(description="禁用词规则")}

    results = await channel_l_runtime.run_filter_for_pipeline(
        candidates=[_banned_word_candidate(), _c_candidate()],
        rule_map=rule_map,
        skill_version=version,
        call_llm_for_review=fake_review,
    )

    assert results[0] == {"ai_suggestion": None, "skip": False}
    assert results[1] == {"ai_suggestion": "成立", "skip": False}

    # 熔断打开：_circuit_open_entry 必须绕过 banned_word（其 rule_code 恰命中 rule_map）
    breaker.allow = lambda: False
    plain = IssueCandidate(
        rule_code="R1",
        severity="warning",
        section_id="sec1",
        title="普通问题",
        description="普通描述",
    )
    results = await channel_l_runtime.run_filter_for_pipeline(
        candidates=[_banned_word_candidate(), plain, _c_candidate()],
        rule_map={**rule_map, "R1": SimpleNamespace(description="普通规则")},
        skill_version=version,
        call_llm_for_review=fake_review,
    )
    # banned_word 不标 unreviewed
    assert results[0] == {"ai_suggestion": None, "skip": False}
    # 对照组：普通候选命中 rule_map，熔断路径确实生效（标 unreviewed）
    assert results[1]["unreviewed"] is True
