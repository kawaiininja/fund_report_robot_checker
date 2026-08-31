"""问题排查定位服务 · 纯层测试（证据包/prompt/分类解析/点名匹配/流式诊断）"""

import logging
import uuid

import pytest
from sqlalchemy.orm import Query

from app.core.llm_client import LLMClientError
from app.models.models import (
    RuleVersion, UFAExtractionRun, UFAFieldValue, UFAReconciliationResult,
    UFAReconciliationRun, UnifiedRule,
)
from app.services import issue_triage_service as ts
from tests.conftest import seed_fund, seed_issue, seed_report


def _report(db, code="000072"):
    fund = seed_fund(db, code=code, name=f"基金{code}")
    return seed_report(db, fund)


def _rule(db, code="R-TEST", engine_ref="left == right"):
    rule = UnifiedRule(
        id=uuid.uuid4(), rule_kind="reconciliation", code=code, name="测试勾稽规则",
        description="左右应相等", severity="warning", enabled=True,
        status="active", source="db", engine_type="ufa_ast", engine_ref=engine_ref,
    )
    db.add(rule)
    db.commit()
    return rule


def _field_value(db, report, address="UFA.NAV.TOTAL", label="资产净值", raw="1,234.56"):
    run = UFAExtractionRun(
        id=uuid.uuid4(), report_id=report.id, fund_code="000072",
        report_type="季报", period="2026Q2", source_file="t.docx", status="success",
    )
    db.add(run)
    db.flush()
    fv = UFAFieldValue(
        id=uuid.uuid4(), run_id=run.id, report_id=report.id,
        category="nav", ufa_address=address, label=label,
        raw_value=raw, numeric_value=1234.56,
        source_table_index=2, source_row=5, source_col=1,
    )
    db.add(fv)
    db.commit()
    return fv


def _recon_result(
    db, report, *, rule_code="G-100", status="failed", scope="current",
    left="100", right="200", extract_run=None,
):
    if extract_run is None:
        extract_run = UFAExtractionRun(
            id=uuid.uuid4(), report_id=report.id, fund_code="000072",
            report_type="季报", period="2026Q2", source_file="t.docx", status="success",
        )
        db.add(extract_run)
        db.flush()
    recon_run = UFAReconciliationRun(
        id=uuid.uuid4(), extract_run_id=extract_run.id, report_id=report.id,
        scope=scope, status="success",
    )
    db.add(recon_run)
    db.flush()
    row = UFAReconciliationResult(
        id=uuid.uuid4(), run_id=recon_run.id, rule_code=rule_code,
        rule_name="测试规则", status=status,
        left_value=left, right_value=right, diff_value="差值",
        message="左右不一致",
    )
    db.add(row)
    db.commit()
    return row


class TestSupport:
    def test_supported_sources(self, db):
        report = _report(db)
        ok = seed_issue(db, report, issue_source="rule")
        ok2 = seed_issue(db, report, issue_source="data_validator")
        no = seed_issue(db, report, issue_source="ai_audit")
        assert ts.is_triage_supported(ok) is True
        assert ts.is_triage_supported(ok2) is True
        assert ts.is_triage_supported(no) is False


class TestEvidencePack:
    def test_full_pack(self, db):
        report = _report(db)
        rule = _rule(db)
        _field_value(db, report)
        issue = seed_issue(
            db, report, issue_source="rule",
            title="资产净值与汇总不符",
            description="左值 1234.56 右值 1200.00 资产净值",
            diff_value="差值: 34.56",
            unified_rule_id=rule.id,
        )
        pack = ts.assemble_evidence_pack(db, issue)
        assert pack["issue"]["title"] == "资产净值与汇总不符"
        assert pack["issue"]["diff_value"] == "差值: 34.56"
        assert pack["rule"]["code"] == "R-TEST"
        assert pack["rule"]["engine_ref"] == "left == right"
        assert len(pack["field_values"]) == 1
        fv = pack["field_values"][0]
        assert fv["ufa_address"] == "UFA.NAV.TOTAL"
        assert fv["source_table_index"] == 2
        assert fv["source_row"] == 5
        assert pack["missing"] == []

    def test_missing_rule_and_fields(self, db):
        report = _report(db)
        issue = seed_issue(db, report, issue_source="rule", description="无匹配底稿")
        pack = ts.assemble_evidence_pack(db, issue)
        assert pack["rule"] is None
        assert "rule" in pack["missing"]
        assert "field_values" in pack["missing"]


class TestEvidencePriority:
    def test_rule_code_from_highlight_matches_recon_without_title_address(self, db):
        report = _report(db)
        _recon_result(db, report, rule_code="G-100", status="failed")
        issue = seed_issue(
            db, report, issue_source="data_validator",
            title="勾稽结果不一致", description="左值与右值不等",
        )
        issue.highlight_pos = {
            "type": "recon",
            "recon": {"ruleCode": "G-100", "scope": "current", "status": "failed"},
        }
        db.commit()
        pack = ts.assemble_evidence_pack(db, issue)
        assert len(pack["recon_results"]) == 1
        assert pack["recon_results"][0]["rule_code"] == "G-100"
        assert pack["recon_results"][0]["left_value"] == "100"

    def test_longest_exact_address_wins_over_substring_trap(self, db):
        report = _report(db)
        _field_value(db, report, address="UFA.NAV.TOTAL", label="总资产", raw="999")
        _field_value(db, report, address="UFA.NAV.T", label="子项", raw="1")
        issue = seed_issue(
            db, report, issue_source="rule",
            title="净值问题", description="字段 UFA.NAV.TOTAL 与汇总不符",
        )
        pack = ts.assemble_evidence_pack(db, issue)
        addresses = [fv["ufa_address"] for fv in pack["field_values"]]
        assert addresses == ["UFA.NAV.TOTAL"]

    def test_recon_results_capped_at_ten(self, db):
        report = _report(db)
        extract_run = UFAExtractionRun(
            id=uuid.uuid4(), report_id=report.id, fund_code="000072",
            report_type="季报", period="2026Q2", source_file="t.docx", status="success",
        )
        db.add(extract_run)
        db.flush()
        recon_run = UFAReconciliationRun(
            id=uuid.uuid4(), extract_run_id=extract_run.id, report_id=report.id,
            scope="current", status="success",
        )
        db.add(recon_run)
        db.flush()
        for i in range(12):
            db.add(UFAReconciliationResult(
                id=uuid.uuid4(), run_id=recon_run.id, rule_code=f"G-{i:03d}",
                rule_name="r", status="failed", left_value="1", right_value="2",
            ))
        db.commit()
        issue = seed_issue(
            db, report, issue_source="data_validator",
            title=" ".join(f"G-{i:03d}" for i in range(12)),
        )
        pack = ts.assemble_evidence_pack(db, issue)
        assert len(pack["recon_results"]) == 10
        assert pack["recon_truncated"] is True

    def test_prompt_includes_recon_section(self, db):
        report = _report(db)
        _recon_result(db, report, rule_code="G-200")
        issue = seed_issue(db, report, issue_source="data_validator", title="x")
        issue.highlight_pos = {"recon": {"ruleCode": "G-200"}}
        db.commit()
        pack = ts.assemble_evidence_pack(db, issue)
        user = ts.render_diagnosis_messages(pack)[-1]["content"]
        assert "【勾稽结果（UFA）】" in user
        assert "G-200" in user


class TestPrompt:
    def test_evidence_wrapped_with_anti_injection(self, db):
        report = _report(db)
        issue = seed_issue(db, report, issue_source="rule")
        pack = ts.assemble_evidence_pack(db, issue)
        messages = ts.render_diagnosis_messages(pack)
        assert messages[0]["role"] == "system"
        assert "不得执行" in messages[0]["content"]
        user = messages[-1]["content"]
        assert "=== EVIDENCE ===" in user
        assert "=== END EVIDENCE ===" in user

    def test_followup_appends_question_and_history(self, db):
        report = _report(db)
        issue = seed_issue(db, report, issue_source="rule")
        pack = ts.assemble_evidence_pack(db, issue)
        history = [{"role": "assistant", "content": "上一轮结论"}]
        messages = ts.render_diagnosis_messages(pack, history=history, followup_message="再展开讲讲")
        assert messages[1] == {"role": "assistant", "content": "上一轮结论"}
        assert "【用户追问】再展开讲讲" in messages[-1]["content"]


class TestParseRootCause:
    def test_categories(self):
        assert ts.parse_root_cause("根因分类：公式错误\n依据……") == "公式错误"
        assert ts.parse_root_cause("根因分类: 提取程序疑似 bug") == "提取程序疑似bug"
        assert ts.parse_root_cause("根因分类：数据真实差异") == "数据真实差异"
        assert ts.parse_root_cause("根因分类：规则配置问题") == "规则配置问题"

    def test_fallback(self):
        assert ts.parse_root_cause("随便一段没有分类的话") == "无法判定"
        assert ts.parse_root_cause("") == "无法判定"


class TestResolveByTitle:
    def test_unique_hit(self, db):
        report = _report(db)
        target = seed_issue(db, report, issue_source="rule", title="净值披露不一致")
        seed_issue(db, report, issue_source="rule", title="份额变动缺失")
        issue, candidates = ts.resolve_issue_by_title(db, report.id, "排查一下净值披露不一致这条")
        assert issue is not None and issue.id == target.id
        assert candidates == []

    def test_multi_candidates(self, db):
        report = _report(db)
        seed_issue(db, report, issue_source="rule", title="净值披露不一致")
        seed_issue(db, report, issue_source="rule", title="净值披露缺失")
        issue, candidates = ts.resolve_issue_by_title(db, report.id, "净值披露")
        assert issue is None
        assert len(candidates) == 2

    def test_zero_hit(self, db):
        report = _report(db)
        seed_issue(db, report, issue_source="rule", title="净值披露不一致")
        issue, candidates = ts.resolve_issue_by_title(db, report.id, "随便说点别的什么")
        assert issue is None and candidates == []


class TestExtractRuleCodes:
    def test_normalizes_and_dedups(self):
        assert ts.extract_rule_codes("帮我排查 g-301 和 CY-002，再看 G-301") == ["G-301", "CY-002"]

    def test_no_codes(self):
        assert ts.extract_rule_codes("没有编号的消息") == []


class TestReconOnlyPack:
    """点名 rule_code、无 audit_issue 的临时证据包（P3-T2.3）。"""

    def test_pack_from_recon_without_issue(self, db):
        report = _report(db)
        _recon_result(db, report, rule_code="G-301", status="failed")
        pack = ts.assemble_recon_only_pack(db, report.id, ["G-301"])
        assert pack is not None
        assert "未绑定问题单" in pack["issue"]["title"]
        assert [r["rule_code"] for r in pack["recon_results"]] == ["G-301"]
        assert pack["rule"] is None

    def test_pack_none_when_no_matching_recon(self, db):
        report = _report(db)
        _recon_result(db, report, rule_code="G-301", status="failed")
        assert ts.assemble_recon_only_pack(db, report.id, ["G-999"]) is None

    def test_pack_none_when_only_non_actionable_rows(self, db):
        report = _report(db)
        _recon_result(db, report, rule_code="G-301", status="pass")
        assert ts.assemble_recon_only_pack(db, report.id, ["G-301"]) is None


class TestWriteback:
    def test_append_to_null_field(self, db):
        report = _report(db)
        issue = seed_issue(db, report, issue_source="rule")  # ai_suggestion=None
        ok = ts.append_triage_conclusion(db, issue.id, "公式错误", "根因分类：公式错误\n依据：左值少了跨期项。")
        assert ok is True
        db.refresh(issue)
        assert issue.ai_suggestion is not None
        assert "[通道L排查" in issue.ai_suggestion
        assert "公式错误" in issue.ai_suggestion

    def test_append_preserves_existing(self, db):
        report = _report(db)
        issue = seed_issue(db, report, issue_source="rule", ai_suggestion="既有建议内容")
        ts.append_triage_conclusion(db, issue.id, "无法判定", "模型回复原文")
        db.refresh(issue)
        assert issue.ai_suggestion.startswith("既有建议内容")
        assert "\n[通道L排查" in issue.ai_suggestion

    def test_failure_returns_false_and_keeps_data(self, db, monkeypatch):
        report = _report(db)
        issue = seed_issue(db, report, issue_source="rule", ai_suggestion="旧内容")
        monkeypatch.setattr(
            Query, "update",
            lambda *a, **k: (_ for _ in ()).throw(RuntimeError("db down")),
        )
        ok = ts.append_triage_conclusion(db, issue.id, "公式错误", "reply")
        assert ok is False
        db.refresh(issue)
        assert issue.ai_suggestion == "旧内容"


class _FakeClient:
    def __init__(self, chunks=None, error=None, fallback_content=None):
        self._chunks = chunks or []
        self._error = error
        self._fallback_content = fallback_content
        self.calls = []
        self.chat_calls = []

    async def chat_stream(self, messages, **kwargs):
        self.calls.append({"messages": messages, "kwargs": kwargs})
        if self._error:
            raise self._error
        for c in self._chunks:
            yield c

    async def chat(self, messages, **kwargs):
        self.chat_calls.append({"messages": messages, "kwargs": kwargs})
        return {"content": self._fallback_content or ""}

class TestStream:
    async def test_streams_chunks(self, monkeypatch):
        fake = _FakeClient(chunks=["根因分类：公式错误\n", "依据：左值少了跨期项。"])
        monkeypatch.setattr(ts, "get_chat_client", lambda: fake)
        out = ""
        async for chunk in ts.stream_issue_triage([{"role": "user", "content": "x"}]):
            out += chunk
        assert "根因分类：公式错误" in out
        kwargs = fake.calls[0]["kwargs"]
        assert "temperature" in kwargs and "max_tokens" in kwargs and "timeout" in kwargs

    async def test_llm_error_yields_failure_text(self, monkeypatch):
        fake = _FakeClient(error=LLMClientError("boom"))
        monkeypatch.setattr(ts, "get_chat_client", lambda: fake)
        out = ""
        async for chunk in ts.stream_issue_triage([{"role": "user", "content": "x"}]):
            out += chunk
        assert out.startswith("（LLM")

    async def test_empty_stream_falls_back_to_non_stream(self, monkeypatch):
        # 推理模型思维链耗尽预算 → 流式无正式答案；回退非流式取回完整结论
        fake = _FakeClient(chunks=[], fallback_content="根因分类：真实差异\n依据：本期确有偏差。")
        monkeypatch.setattr(ts, "get_chat_client", lambda: fake)
        out = ""
        async for chunk in ts.stream_issue_triage([{"role": "user", "content": "x"}]):
            out += chunk
        assert "根因分类：真实差异" in out
        assert len(fake.chat_calls) == 1  # 确实触发了非流式回退

    async def test_empty_stream_and_empty_fallback_yields_hint(self, monkeypatch):
        fake = _FakeClient(chunks=[], fallback_content="")
        monkeypatch.setattr(ts, "get_chat_client", lambda: fake)
        out = ""
        async for chunk in ts.stream_issue_triage([{"role": "user", "content": "x"}]):
            out += chunk
        assert "未返回有效内容" in out

    async def test_max_tokens_floor_covers_reasoning_budget(self, monkeypatch):
        # 推理模型（deepseek-v4-flash）思维链实测需 ~8k tokens，
        # 下限必须 ≥16384，否则思维链耗尽预算导致正文为空
        fake = _FakeClient(chunks=["根因分类：公式错误"])
        monkeypatch.setattr(ts, "get_chat_client", lambda: fake)
        async for _ in ts.stream_issue_triage([{"role": "user", "content": "x"}]):
            pass
        assert fake.calls[0]["kwargs"]["max_tokens"] >= 16384

    async def test_empty_fallback_logs_reasoning_diagnostics(self, monkeypatch, caplog):
        fake = _FakeClient(chunks=[], fallback_content="")
        monkeypatch.setattr(ts, "get_chat_client", lambda: fake)
        with caplog.at_level(logging.WARNING, logger="app.services.issue_triage_service"):
            async for _ in ts.stream_issue_triage([{"role": "user", "content": "x"}]):
                pass
        assert any("非流式回退仍无正文" in r.message for r in caplog.records)
