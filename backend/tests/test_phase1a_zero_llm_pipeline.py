"""Phase 1a Task 3：零 LLM 主管线确定性执行测试。

- 零 LLM 模式：解析 + 通道 U + 单次确定性禁用词扫描，绝不外发
  （Stage 2.5 LLM 提取 / Stage 3 调度 / 通道 B/C/L 全部跳过）；
- 主管线落库 parsed_structure["sections"]；audit_only 复用旧 sections，
  但绝不读取旧 extracted_data 走通道 B；
- 禁用词扫描由 audit_channel_banned_words_enabled 独立开关控制，
  通道 C 开关不改变禁用词执行；标准模式同一命中只出现一条 banned_word；
- 禁用词候选的 quote/highlight_pos 经 _build_highlight_pos 合并后不丢失。
"""

import uuid
from types import SimpleNamespace
from unittest.mock import MagicMock

import httpx
import pytest
from docx import Document

from app.core import file_safety
from app.core.llm_client import LLMClient
from app.models.models import AuditIssue, ExtractedBasicInfo, SystemConfig
from app.routers import tasks as router_tasks
from app.services import (
    audit_pipeline,
    banned_word_service,
    channel_u_service,
    db_validator,
    extraction_dispatcher,
    extraction_pipeline,
    text_audit_config_service,
    text_auditor,
)
from tests.conftest import _TestingSessionLocal
from tests.test_audit_pipeline_c_gate import (  # noqa: F401  复用 fixture / 工厂
    _make_report_with_session,
    bind_pipeline_db,
)

# 内置快照禁用词「保证」的同段正文：>50 字符，且只命中一次
_LONG_BANNED_SECTION_TEXT = (
    "本基金基金管理人保证本报告所载资料不存在虚假记载、误导性陈述或重大遗漏，"
    "并对其真实性、准确性、完整性承担个别及连带责任，投资者应仔细阅读完整报告。"
)


@pytest.fixture
def prepared_report(db, tmp_path, monkeypatch):
    report, _session = _make_report_with_session(db)
    docx_path = tmp_path / "annual.docx"
    document = Document()
    document.add_heading("重要提示", level=1)
    document.add_paragraph("本基金基金管理人保证本报告所载资料不存在虚假记载、误导性陈述或重大遗漏。")
    document.add_heading("管理人报告", level=1)
    document.add_paragraph(
        "本基金力争为投资者实现稳健保证保本收益的目标，但任何收益均不构成承诺。"
        "基金管理人提醒投资者，过往业绩不预示未来表现，投资需谨慎。"
    )
    document.save(docx_path)
    report.file_url = str(docx_path)
    db.commit()
    monkeypatch.setattr(file_safety, "safe_resolve_upload_path", lambda _url: docx_path)
    monkeypatch.setattr(text_audit_config_service, "SessionLocal", _TestingSessionLocal)
    text_audit_config_service.invalidate()
    for name in ("init_task", "update_task_progress", "complete_task", "fail_task", "_save"):
        monkeypatch.setattr(router_tasks, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(router_tasks, "_load", lambda *args, **kwargs: None)
    yield report
    text_audit_config_service.invalidate()


@pytest.fixture
def stub_numeric_channels(monkeypatch):
    calls = {"u": 0, "b": 0}

    def fake_u(**kwargs):
        calls["u"] += 1
        return SimpleNamespace(issues=[], summary={"rules_total": 0})

    def fake_b(*args, **kwargs):
        calls["b"] += 1
        return SimpleNamespace(issues=[], checked_fields=0)

    monkeypatch.setattr(channel_u_service, "run_channel_u", fake_u)
    monkeypatch.setattr(db_validator, "run_db_validation", fake_b)
    return calls


def _long_section(section_id: str = "sec1", title: str = "重要提示") -> dict:
    return {
        "id": section_id,
        "title": title,
        "full_text": _LONG_BANNED_SECTION_TEXT,
        "paragraphs": [{"text": _LONG_BANNED_SECTION_TEXT}],
    }


def _ban_llm_and_network(monkeypatch):
    async def forbidden(*args, **kwargs):
        raise AssertionError("zero-LLM mode attempted an external call")

    monkeypatch.setattr(httpx.AsyncClient, "send", forbidden)
    for name in ("chat", "chat_json", "chat_stream"):
        monkeypatch.setattr(LLMClient, name, forbidden, raising=False)


def _spy_llm(monkeypatch) -> MagicMock:
    """LLM/网络外发可计数间谍：一旦被调用即抛断言，未调用时 call_count==0。"""

    async def forbidden(*args, **kwargs):
        raise AssertionError("zero-LLM mode attempted an external call")

    llm_spy = MagicMock(side_effect=forbidden)
    monkeypatch.setattr(httpx.AsyncClient, "send", llm_spy)
    for name in ("chat", "chat_json", "chat_stream"):
        monkeypatch.setattr(LLMClient, name, llm_spy, raising=False)
    return llm_spy


@pytest.mark.parametrize("audit_only", [False, True])
async def test_zero_llm_pipeline_never_calls_llm_or_channel_b(
    audit_only, db, monkeypatch, prepared_report, bind_pipeline_db, stub_numeric_channels
):
    _ban_llm_and_network(monkeypatch)
    monkeypatch.setattr(audit_pipeline.settings, "SERVER_ZERO_LLM_MODE", True)
    monkeypatch.setattr(audit_pipeline.settings, "LLM_API_KEY", "sk-nonempty")
    if audit_only:
        prepared_report.parsed_structure = {
            **prepared_report.parsed_structure,
            "source_format": "docx",
            "extracted_data": {"legacy": "must-not-run-channel-b"},
        }
    else:
        prepared_report.parsed_structure = None
    db.commit()

    await audit_pipeline.run_audit_pipeline(
        "task-zero", str(prepared_report.id), str(prepared_report.sessions[0].id), audit_only=audit_only
    )
    db.refresh(prepared_report)
    assert prepared_report.parsed_structure["sections"]
    if not audit_only:
        assert any("管理人报告" in (s.get("title") or "") for s in prepared_report.parsed_structure["sections"])
    assert stub_numeric_channels["u"] == 1
    assert stub_numeric_channels["b"] == 0


def test_banned_candidate_highlight_survives_pipeline_builder():
    from app.services.audit_pipeline import _build_highlight_pos
    from app.services.banned_word_service import run_banned_word_scan

    words = (SimpleNamespace(code="保本", name="保本", content="不得承诺保本"),)
    sections = [{
        "id": "sec_1", "title": "管理人报告",
        # 扫描器要求 full_text.strip() >= 50 字符，brief 片段原文 47 字符会被跳过，
        # 此处最小补齐以满足扫描前置条件（保持命中「保本」不变）
        "full_text": "本基金力争稳健保本收益，但过往业绩不预示未来表现，投资者应仔细阅读完整报告并充分认识投资风险。请投资者理性判断。",
    }]
    candidate = run_banned_word_scan(sections, banned_words=words)[0]
    pos = _build_highlight_pos(candidate)
    assert pos["nodeId"] == "sec_1"
    assert pos["quote"] == candidate.quote
    assert "保本" in pos["quote"]


async def test_banned_word_flag_disables_deterministic_scan(
    db, monkeypatch, prepared_report, bind_pipeline_db, stub_numeric_channels
):
    """audit_channel_banned_words_enabled=false 时扫描次数为 0、无 banned_word 落库。"""
    db.add(SystemConfig(key="audit_channel_banned_words_enabled", value="false"))
    db.commit()
    prepared_report.parsed_structure = {
        **prepared_report.parsed_structure,
        "source_format": "docx",
        "sections": [_long_section()],
    }
    db.commit()

    scan_calls = {"n": 0}

    def counting_scan(sections, *, banned_words):
        scan_calls["n"] += 1
        return []

    monkeypatch.setattr(banned_word_service, "run_banned_word_scan", counting_scan)
    monkeypatch.setattr(audit_pipeline.settings, "SERVER_ZERO_LLM_MODE", True)
    monkeypatch.setattr(audit_pipeline.settings, "LLM_API_KEY", "sk-nonempty")

    await audit_pipeline.run_audit_pipeline(
        "task-flag-off", str(prepared_report.id), str(prepared_report.sessions[0].id),
        audit_only=True,
    )

    assert scan_calls["n"] == 0
    banned = (
        db.query(AuditIssue)
        .filter(
            AuditIssue.report_id == prepared_report.id,
            AuditIssue.issue_source == "banned_word",
        )
        .all()
    )
    assert banned == []


async def test_channel_c_flag_does_not_gate_banned_word_scan(
    db, monkeypatch, prepared_report, bind_pipeline_db, stub_numeric_channels
):
    """通道 C 关闭不改变禁用词执行：零 LLM 下仍扫描一次并落库 banned_word。"""
    db.add(SystemConfig(key="audit_channel_c_enabled", value="false"))
    db.commit()
    prepared_report.parsed_structure = {
        **prepared_report.parsed_structure,
        "source_format": "docx",
        "sections": [_long_section()],
    }
    db.commit()

    real_scan = banned_word_service.run_banned_word_scan
    scan_calls = {"n": 0}

    def counting_scan(sections, *, banned_words):
        scan_calls["n"] += 1
        return real_scan(sections, banned_words=banned_words)

    monkeypatch.setattr(banned_word_service, "run_banned_word_scan", counting_scan)
    monkeypatch.setattr(audit_pipeline.settings, "SERVER_ZERO_LLM_MODE", True)
    monkeypatch.setattr(audit_pipeline.settings, "LLM_API_KEY", "sk-nonempty")

    await audit_pipeline.run_audit_pipeline(
        "task-c-off", str(prepared_report.id), str(prepared_report.sessions[0].id),
        audit_only=True,
    )

    assert scan_calls["n"] == 1
    banned = (
        db.query(AuditIssue)
        .filter(
            AuditIssue.report_id == prepared_report.id,
            AuditIssue.issue_source == "banned_word",
        )
        .all()
    )
    assert len(banned) == 1
    # 高亮在主管线重建后仍保留 quote（含偏移）
    assert banned[0].highlight_pos
    assert "保证" in (banned[0].highlight_pos.get("quote") or "")


async def test_standard_mode_banned_word_hit_persists_single_issue(
    db, monkeypatch, prepared_report, bind_pipeline_db, stub_numeric_channels
):
    """标准模式：run_text_audit 不再产出禁用词，同一命中只出现一条 banned_word。"""
    prepared_report.parsed_structure = {
        **prepared_report.parsed_structure,
        "source_format": "docx",
        "sections": [_long_section()],
    }
    db.commit()

    async def fake_run_text_audit(*args, **kwargs):
        return []

    monkeypatch.setattr(text_auditor, "run_text_audit", fake_run_text_audit)
    monkeypatch.setattr(audit_pipeline.settings, "SERVER_ZERO_LLM_MODE", False)
    monkeypatch.setattr(audit_pipeline.settings, "LLM_API_KEY", "sk-nonempty")

    await audit_pipeline.run_audit_pipeline(
        "task-standard", str(prepared_report.id), str(prepared_report.sessions[0].id),
        audit_only=True,
    )

    banned = (
        db.query(AuditIssue)
        .filter(
            AuditIssue.report_id == prepared_report.id,
            AuditIssue.issue_source == "banned_word",
        )
        .all()
    )
    assert len(banned) == 1
    assert banned[0].highlight_pos
    assert "保证" in (banned[0].highlight_pos.get("quote") or "")


async def test_zero_llm_extraction_pipeline_skips_llm_extraction(
    db, monkeypatch, prepared_report, bind_pipeline_db, stub_numeric_channels
):
    """零 LLM 下 run_extraction_pipeline 不调用 LLM 提取与 Stage 3 调度。"""
    from app.services import extraction as extraction_module

    calls = {"llm_extract": 0, "dispatch": 0}

    async def forbidden_extract(*args, **kwargs):
        calls["llm_extract"] += 1
        raise RuntimeError("zero-LLM mode must not run LLM extraction")

    async def forbidden_dispatch(*args, **kwargs):
        calls["dispatch"] += 1
        raise RuntimeError("zero-LLM mode must not run extraction dispatcher")

    monkeypatch.setattr(extraction_module, "extract_structured_data", forbidden_extract)
    monkeypatch.setattr(
        extraction_dispatcher.ExtractionDispatcher, "dispatch", forbidden_dispatch
    )
    # extraction_pipeline 按值导入任务函数，需在源模块命名空间替换
    for name in ("init_task", "update_task_progress", "fail_task"):
        monkeypatch.setattr(extraction_pipeline, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(router_tasks, "_save", lambda *args, **kwargs: None)
    monkeypatch.setattr(router_tasks, "_load", lambda *args, **kwargs: None)
    monkeypatch.setattr(audit_pipeline.settings, "SERVER_ZERO_LLM_MODE", True)
    monkeypatch.setattr(audit_pipeline.settings, "LLM_API_KEY", "sk-nonempty")

    async def fake_run_text_audit(*args, **kwargs):
        return []

    monkeypatch.setattr(text_auditor, "run_text_audit", fake_run_text_audit)
    _ban_llm_and_network(monkeypatch)

    await extraction_pipeline.run_extraction_pipeline(
        "task-extract-zero", str(prepared_report.id)
    )

    assert calls == {"llm_extract": 0, "dispatch": 0}
    db.refresh(prepared_report)
    assert prepared_report.parsed_structure["sections"]
    assert any(
        "管理人报告" in (s.get("title") or "")
        for s in prepared_report.parsed_structure["sections"]
    )


async def test_zero_llm_extraction_preserves_existing_extracted_rows(
    db, monkeypatch, prepared_report, bind_pipeline_db, stub_numeric_channels
):
    """零 LLM 重跑提取不得清空既有 LLM 提取产物（extracted_* 表原样保留）。"""
    seeded = ExtractedBasicInfo(
        id=uuid.uuid4(),
        report_id=prepared_report.id,
        file_path="/legacy/llm-extraction.docx",
        file_name="legacy-llm-extraction.docx",
        fund_code="000312",
        fund_name="历史提取基金",
        report_date="2025-12-31",
        fund_type="混合型",
        share_class="总",
        report_type="年报",
    )
    db.add(seeded)
    db.commit()

    # extraction_pipeline 按值导入任务函数，需在源模块命名空间替换
    for name in ("init_task", "update_task_progress", "fail_task"):
        monkeypatch.setattr(extraction_pipeline, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(router_tasks, "_save", lambda *args, **kwargs: None)
    monkeypatch.setattr(router_tasks, "_load", lambda *args, **kwargs: None)
    monkeypatch.setattr(audit_pipeline.settings, "SERVER_ZERO_LLM_MODE", True)
    monkeypatch.setattr(audit_pipeline.settings, "LLM_API_KEY", "sk-nonempty")

    async def fake_run_text_audit(*args, **kwargs):
        return []

    monkeypatch.setattr(text_auditor, "run_text_audit", fake_run_text_audit)
    _ban_llm_and_network(monkeypatch)

    await extraction_pipeline.run_extraction_pipeline(
        "task-extract-preserve", str(prepared_report.id)
    )

    rows = (
        db.query(ExtractedBasicInfo)
        .filter(ExtractedBasicInfo.report_id == prepared_report.id)
        .all()
    )
    assert [row.id for row in rows] == [seeded.id], (
        "zero-LLM 重跑不得删除既有 extracted_* 行"
    )
    assert rows[0].file_name == "legacy-llm-extraction.docx"
    db.refresh(prepared_report)
    assert prepared_report.parsed_structure["sections"]


async def test_zero_llm_extraction_preserves_llm_extraction_artifacts(
    db, monkeypatch, prepared_report, bind_pipeline_db, stub_numeric_channels
):
    """提取入口全量重解析时，同样必须保留历史 LLM JSON 产物。"""
    old_extracted = {
        "report_info": {"fund_code": "000312", "fund_name": "历史提取基金"},
        "share_changes": {"total": {"opening_shares": "100", "closing_shares": "120"}},
        "income_statement": {"operating_income": "12345"},
    }
    old_output = {"data_points": [{"field": "nav_growth_rate", "value": "1.23"}]}
    old_warnings = ["缺少 class_c 财务指标数据"]
    prepared_report.parsed_structure = {
        "extracted_data": old_extracted,
        "extraction_output": old_output,
        "extraction_warnings": old_warnings,
    }
    db.commit()

    for name in ("init_task", "update_task_progress", "fail_task"):
        monkeypatch.setattr(extraction_pipeline, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(router_tasks, "_save", lambda *args, **kwargs: None)
    monkeypatch.setattr(router_tasks, "_load", lambda *args, **kwargs: None)
    monkeypatch.setattr(audit_pipeline.settings, "SERVER_ZERO_LLM_MODE", True)
    monkeypatch.setattr(audit_pipeline.settings, "LLM_API_KEY", "sk-nonempty")

    async def fake_run_text_audit(*args, **kwargs):
        return []

    monkeypatch.setattr(text_auditor, "run_text_audit", fake_run_text_audit)
    _ban_llm_and_network(monkeypatch)

    await extraction_pipeline.run_extraction_pipeline(
        "task-extract-json-carry", str(prepared_report.id)
    )

    db.refresh(prepared_report)
    assert prepared_report.parsed_structure["sections"]
    assert prepared_report.parsed_structure["extracted_data"] == old_extracted
    assert prepared_report.parsed_structure["extraction_output"] == old_output
    assert prepared_report.parsed_structure["extraction_warnings"] == old_warnings


async def test_zero_llm_fresh_parse_preserves_llm_extraction_artifacts(
    db, monkeypatch, prepared_report, bind_pipeline_db, stub_numeric_channels
):
    """零 LLM 全量重解析重建 parsed_structure 时，保留既有 LLM 提取产物。"""
    _ban_llm_and_network(monkeypatch)
    old_extracted = {
        "report_info": {"fund_code": "000312", "fund_name": "历史提取基金"},
        "financial_indicators": [{"name": "本期已实现收益", "amounts": "12345"}],
    }
    old_output = {"data_points": [{"field": "nav_growth_rate", "value": "1.23"}]}
    old_warnings = ["缺少 class_c 财务指标数据"]
    # 旧 parsed_structure 只含 LLM 提取产物，无 sections / source_format
    prepared_report.parsed_structure = {
        "extracted_data": old_extracted,
        "extraction_output": old_output,
        "extraction_warnings": old_warnings,
    }
    # 旧结构缺 source_format 时管线按 pdf 文本路径处理；正文经独立列提供（H-5）
    prepared_report.raw_text = (
        "重要提示\n"
        "本基金基金管理人保证本报告所载资料不存在虚假记载、误导性陈述或重大遗漏。\n\n"
        "管理人报告\n"
        "本基金力争为投资者实现稳健保证保本收益的目标，但任何收益均不构成承诺。"
        "基金管理人提醒投资者，过往业绩不预示未来表现，投资需谨慎。"
    )
    db.commit()

    monkeypatch.setattr(audit_pipeline.settings, "SERVER_ZERO_LLM_MODE", True)
    monkeypatch.setattr(audit_pipeline.settings, "LLM_API_KEY", "sk-nonempty")

    await audit_pipeline.run_audit_pipeline(
        "task-fresh-carry",
        str(prepared_report.id),
        str(prepared_report.sessions[0].id),
        audit_only=False,
    )

    db.refresh(prepared_report)
    new_structure = prepared_report.parsed_structure
    assert new_structure["sections"], "全量重解析必须重建 sections"
    assert new_structure["source_format"]
    assert new_structure["extracted_data"] == old_extracted
    assert new_structure["extraction_output"] == old_output
    assert new_structure["extraction_warnings"] == old_warnings
    # 零 LLM 绝不消费旧 extracted_data 走通道 B
    assert stub_numeric_channels["u"] == 1
    assert stub_numeric_channels["b"] == 0


# ---------------------------------------------------------------------------
# FR-M7：零 LLM 进度信号不得虚假上报未执行的 LLM 阶段
# ---------------------------------------------------------------------------


async def test_zero_llm_pipeline_skips_llm_and_content_extraction_stage_signals(
    db, monkeypatch, prepared_report, bind_pipeline_db, stub_numeric_channels
):
    """零 LLM 模式：不发 llm_extraction / content_extraction 进度与 scan-log
    子阶段（不虚假上报未执行的 LLM 阶段），且零 LLM 外发。"""
    llm_spy = _spy_llm(monkeypatch)
    monkeypatch.setattr(audit_pipeline.settings, "SERVER_ZERO_LLM_MODE", True)
    monkeypatch.setattr(audit_pipeline.settings, "LLM_API_KEY", "sk-nonempty")
    prepared_report.parsed_structure = None
    db.commit()

    progress_spy = MagicMock()
    scan_stage_spy = MagicMock()
    # run_audit_pipeline 在函数体内从 router_tasks 按值导入 update_task_progress
    monkeypatch.setattr(router_tasks, "update_task_progress", progress_spy)
    # audit_pipeline 模块级按值导入 update_scan_log_stage
    monkeypatch.setattr(audit_pipeline, "update_scan_log_stage", scan_stage_spy)

    await audit_pipeline.run_audit_pipeline(
        "task-zero-progress",
        str(prepared_report.id),
        str(prepared_report.sessions[0].id),
        audit_only=False,
    )

    stage_names = [call.args[1] for call in progress_spy.call_args_list]
    sub_stages = [call.kwargs.get("sub_stage") for call in scan_stage_spy.call_args_list]
    assert "llm_extraction" not in stage_names
    assert "content_extraction" not in stage_names
    assert "llm_extraction" not in sub_stages
    assert "content_extraction" not in sub_stages
    # 非审计捷径（audit_only=False）确实走完了常规阶段，证明 spy 捕获到阶段信号
    assert "doc_parse" in stage_names
    assert "parallel_audit" in stage_names
    assert llm_spy.call_count == 0


async def test_zero_llm_extraction_pipeline_skips_llm_extraction_stage_signals(
    db, monkeypatch, prepared_report, bind_pipeline_db, stub_numeric_channels
):
    """零 LLM 模式：extraction_pipeline 不发 llm_extraction scan-log 子阶段；
    进度/子阶段均不含两个 LLM 阶段，且零 LLM 外发。"""
    llm_spy = _spy_llm(monkeypatch)
    monkeypatch.setattr(audit_pipeline.settings, "SERVER_ZERO_LLM_MODE", True)
    monkeypatch.setattr(audit_pipeline.settings, "LLM_API_KEY", "sk-nonempty")

    # extraction_pipeline 按值导入任务函数与 scan-log 更新，需在源模块命名空间替换
    for name in ("init_task", "fail_task"):
        monkeypatch.setattr(extraction_pipeline, name, lambda *args, **kwargs: None)
    progress_spy = MagicMock()
    scan_stage_spy = MagicMock()
    audit_scan_stage_spy = MagicMock()
    monkeypatch.setattr(extraction_pipeline, "update_task_progress", progress_spy)
    monkeypatch.setattr(extraction_pipeline, "update_scan_log_stage", scan_stage_spy)
    # 后续 audit_only 审核阶段同样不得发这两个子阶段
    monkeypatch.setattr(audit_pipeline, "update_scan_log_stage", audit_scan_stage_spy)
    monkeypatch.setattr(router_tasks, "_save", lambda *args, **kwargs: None)
    monkeypatch.setattr(router_tasks, "_load", lambda *args, **kwargs: None)

    async def fake_run_text_audit(*args, **kwargs):
        return []

    monkeypatch.setattr(text_auditor, "run_text_audit", fake_run_text_audit)

    await extraction_pipeline.run_extraction_pipeline(
        "task-extract-zero-signals", str(prepared_report.id)
    )

    stage_names = [call.args[1] for call in progress_spy.call_args_list]
    sub_stages = [call.kwargs.get("sub_stage") for call in scan_stage_spy.call_args_list]
    sub_stages += [
        call.kwargs.get("sub_stage") for call in audit_scan_stage_spy.call_args_list
    ]
    assert "llm_extraction" not in stage_names
    assert "content_extraction" not in stage_names
    assert "llm_extraction" not in sub_stages
    assert "content_extraction" not in sub_stages
    # 提取阶段确实走完了常规信号，证明 spy 捕获到阶段
    assert "doc_parse" in [call.kwargs.get("sub_stage") for call in scan_stage_spy.call_args_list]
    assert "info_extract" in stage_names
    assert llm_spy.call_count == 0


async def test_standard_mode_emits_llm_and_content_extraction_stage_signals_in_order(
    db, monkeypatch, prepared_report, bind_pipeline_db, stub_numeric_channels
):
    """标准模式对照：两个 LLM 阶段按原 0.4/0.45 → 1.0 顺序出现，
    证明零 LLM 修复没有把阶段信号整体抹掉（避免「全部阶段消失」误绿）。"""
    from app.services import extraction as extraction_module

    prepared_report.parsed_structure = None
    db.commit()

    async def fake_extract(*args, **kwargs):
        return SimpleNamespace(to_parsed_structure_data=lambda: {})

    async def fake_dispatch(*args, **kwargs):
        return None

    async def fake_run_text_audit(*args, **kwargs):
        return []

    monkeypatch.setattr(extraction_module, "extract_structured_data", fake_extract)
    monkeypatch.setattr(extraction_dispatcher.ExtractionDispatcher, "dispatch", fake_dispatch)
    monkeypatch.setattr(text_auditor, "run_text_audit", fake_run_text_audit)
    monkeypatch.setattr(audit_pipeline.settings, "SERVER_ZERO_LLM_MODE", False)
    monkeypatch.setattr(audit_pipeline.settings, "LLM_API_KEY", "sk-nonempty")

    progress_spy = MagicMock()
    scan_stage_spy = MagicMock()
    monkeypatch.setattr(router_tasks, "update_task_progress", progress_spy)
    monkeypatch.setattr(audit_pipeline, "update_scan_log_stage", scan_stage_spy)

    await audit_pipeline.run_audit_pipeline(
        "task-standard-progress",
        str(prepared_report.id),
        str(prepared_report.sessions[0].id),
        audit_only=False,
    )

    stage_progresses = [
        (call.args[1], call.args[2])
        for call in progress_spy.call_args_list
        if call.args[1] in ("llm_extraction", "content_extraction")
    ]
    assert stage_progresses == [
        ("llm_extraction", 0.4),
        ("llm_extraction", 1.0),
        ("content_extraction", 0.45),
        ("content_extraction", 1.0),
    ]
    sub_stages = [call.kwargs.get("sub_stage") for call in scan_stage_spy.call_args_list]
    assert "llm_extraction" in sub_stages
    assert "content_extraction" in sub_stages
    assert sub_stages.index("llm_extraction") < sub_stages.index("content_extraction")


# ---------------------------------------------------------------------------
# FR-M19：零 LLM 保留历史提取产物 / 标准模式空结果仍 persist 一次（对照）
# ---------------------------------------------------------------------------


async def test_zero_llm_extraction_rerun_keeps_historical_tables_and_json(
    db, monkeypatch, prepared_report, bind_pipeline_db, stub_numeric_channels
):
    """零 LLM 重跑同时保留历史 extracted_* 表与 LLM JSON 产物（不得误删跨期数据）。"""
    seeded = ExtractedBasicInfo(
        id=uuid.uuid4(),
        report_id=prepared_report.id,
        file_path="/legacy/llm-extraction.docx",
        file_name="legacy-llm-extraction.docx",
        fund_code="000312",
        fund_name="历史提取基金",
        report_date="2025-12-31",
        fund_type="混合型",
        share_class="总",
        report_type="年报",
    )
    db.add(seeded)
    db.commit()

    old_extracted = {
        "report_info": {"fund_code": "000312", "fund_name": "历史提取基金"},
        "income_statement": {"operating_income": "12345"},
    }
    old_output = {"data_points": [{"field": "nav_growth_rate", "value": "1.23"}]}
    prepared_report.parsed_structure = {
        "extracted_data": old_extracted,
        "extraction_output": old_output,
    }
    db.commit()

    for name in ("init_task", "update_task_progress", "fail_task"):
        monkeypatch.setattr(extraction_pipeline, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(router_tasks, "_save", lambda *args, **kwargs: None)
    monkeypatch.setattr(router_tasks, "_load", lambda *args, **kwargs: None)
    monkeypatch.setattr(audit_pipeline.settings, "SERVER_ZERO_LLM_MODE", True)
    monkeypatch.setattr(audit_pipeline.settings, "LLM_API_KEY", "sk-nonempty")

    async def fake_run_text_audit(*args, **kwargs):
        return []

    monkeypatch.setattr(text_auditor, "run_text_audit", fake_run_text_audit)
    _ban_llm_and_network(monkeypatch)

    await extraction_pipeline.run_extraction_pipeline(
        "task-zero-history", str(prepared_report.id)
    )

    rows = (
        db.query(ExtractedBasicInfo)
        .filter(ExtractedBasicInfo.report_id == prepared_report.id)
        .all()
    )
    assert [row.id for row in rows] == [seeded.id], (
        "零 LLM 重跑不得删除既有 extracted_* 行"
    )
    db.refresh(prepared_report)
    assert prepared_report.parsed_structure["sections"]
    assert prepared_report.parsed_structure["extracted_data"] == old_extracted
    assert prepared_report.parsed_structure["extraction_output"] == old_output


async def test_standard_mode_extraction_persists_once_with_empty_results(
    db, monkeypatch, prepared_report, bind_pipeline_db, stub_numeric_channels
):
    """标准模式对照：即使 LLM 提取结果为空，也必须 persist_extracted_data 一次。

    证明零 LLM 的跳过分支没有把标准模式的“先删后插”一并跳过（避免误清空）。
    """
    from app.services import extraction as extraction_module
    from app.services import extraction_persistence

    prepared_report.parsed_structure = None
    db.commit()

    async def fake_extract(*args, **kwargs):
        return SimpleNamespace(to_parsed_structure_data=lambda: {})

    async def fake_dispatch(*args, **kwargs):
        return None

    async def fake_run_text_audit(*args, **kwargs):
        return []

    monkeypatch.setattr(extraction_module, "extract_structured_data", fake_extract)
    monkeypatch.setattr(extraction_dispatcher.ExtractionDispatcher, "dispatch", fake_dispatch)
    monkeypatch.setattr(text_auditor, "run_text_audit", fake_run_text_audit)
    monkeypatch.setattr(audit_pipeline.settings, "SERVER_ZERO_LLM_MODE", False)
    monkeypatch.setattr(audit_pipeline.settings, "LLM_API_KEY", "sk-nonempty")

    persist_calls = []
    real_persist = extraction_persistence.persist_extracted_data

    def spy_persist(*args, **kwargs):
        persist_calls.append(kwargs.get("file_name"))
        return real_persist(*args, **kwargs)

    monkeypatch.setattr(extraction_persistence, "persist_extracted_data", spy_persist)
    for name in ("init_task", "update_task_progress", "fail_task"):
        monkeypatch.setattr(extraction_pipeline, name, lambda *args, **kwargs: None)
    monkeypatch.setattr(router_tasks, "_save", lambda *args, **kwargs: None)
    monkeypatch.setattr(router_tasks, "_load", lambda *args, **kwargs: None)

    await extraction_pipeline.run_extraction_pipeline(
        "task-standard-persist", str(prepared_report.id)
    )

    assert len(persist_calls) == 1
