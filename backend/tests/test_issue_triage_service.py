"""问题排查定位服务 · 纯层测试（证据包/prompt/分类解析/点名匹配/流式诊断）"""

import uuid

import pytest
from sqlalchemy.orm import Query

from app.core.llm_client import LLMClientError
from app.models.models import RuleVersion, UFAExtractionRun, UFAFieldValue, UnifiedRule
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
    def __init__(self, chunks=None, error=None):
        self._chunks = chunks or []
        self._error = error
        self.calls = []

    async def chat_stream(self, messages, **kwargs):
        self.calls.append({"messages": messages, "kwargs": kwargs})
        if self._error:
            raise self._error
        for c in self._chunks:
            yield c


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
