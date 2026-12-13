"""Phase 1a Task 4：Scoped Diff 与来源隔离聚合。

- diff 仅消除本次实际执行通道（executed_scopes）作用域内的待处理行：
  跳过通道 U/B/C 时，存量待处理的 data_validator / ai_audit 行保持「待处理」；
- merge key 带 issue_source，外来来源行不再被同形自有来源覆盖/合并；
- 旧禁用词形态 ai_audit 行（title 前缀「禁用词：」+ description 前缀
  「命中禁用词「」）仅在禁用词扫描实际执行时置「已消除」，并写入 banned_word 新行；
- replace 仅重建自有来源（含 rule / banned_word），huaanwork_* 等外来行永不动；
- 主管线（零 LLM）留存测试：即使 audit_only 复用旧 sections/extracted_data，
  通道 B 也不执行，存量待处理行不被误消除。
"""

import pytest

from app.models.models import AuditIssue
from app.services import audit_pipeline, text_audit_config_service
from app.services.docx_preprocessor import preprocess_docx
from app.services.prompt_assembler import BannedWordItem
from app.services.result_aggregator import persist_pipeline_issues

from tests.conftest import seed_fund, seed_issue, seed_report
from tests.test_audit_pipeline_c_gate import bind_pipeline_db  # noqa: F401  复用 fixture
from tests.test_phase1a_zero_llm_pipeline import (  # noqa: F401  复用 Task 3 双标题 DOCX 夹具与 U/B stub
    _ban_llm_and_network,
    prepared_report,
    stub_numeric_channels,
)


# ---------- 直接调用 persist_pipeline_issues 的作用域/来源隔离矩阵 ----------


def test_zero_llm_scoped_diff_preserves_skipped_channels_and_splits_legacy_banned(db):
    report = seed_report(db, seed_fund(db))
    legacy_text = seed_issue(db, report, issue_source="ai_audit", title="文字表述不当", description="普通 LLM 问题", status="待处理")
    legacy_banned = seed_issue(db, report, issue_source="ai_audit", title="禁用词：保本", description="命中禁用词「保本」：旧扫描", status="待处理")
    channel_b = seed_issue(db, report, issue_source="data_validator", title="DB 跨期校验失败", description="旧通道 B", status="待处理")
    external = seed_issue(db, report, issue_source="huaanwork_compliance", title="禁用词：保本", description="命中禁用词「保本」：旧扫描", status="已确认")

    persist_pipeline_issues(
        db, report.id,
        [{
            "issue_source": "banned_word", "element_type": "text", "section": "sec_1",
            "title": "禁用词：保本", "severity": "danger",
            "description": "命中禁用词「保本」：旧扫描", "status": "待处理",
        }],
        mode="diff", executed_scopes={"u": False, "b": False, "banned_words": True, "c": False},
    )
    db.flush()
    assert legacy_text.status == "待处理"
    assert legacy_banned.status == "已消除"
    assert channel_b.status == "待处理"
    assert external.status == "已确认"
    assert external.issue_source == "huaanwork_compliance"
    rows = db.query(type(legacy_banned)).filter_by(report_id=report.id, issue_source="banned_word").all()
    assert len(rows) == 1
    assert rows[0].id != legacy_banned.id


def test_replace_mode_rebuilds_only_pipeline_owned_sources(db):
    """rule_admin 重跑（replace）只重建自有来源（含 rule / banned_word），外来已确认行保持。"""
    report = seed_report(db, seed_fund(db, code="040101"))
    seed_issue(db, report, issue_source="rule", title="旧规则问题")
    seed_issue(db, report, issue_source="banned_word", title="禁用词：保本", description="命中禁用词「保本」：旧扫描")
    seed_issue(db, report, issue_source="ai_audit", title="已确认文字问题", status="已确认")
    external = seed_issue(db, report, issue_source="huaanwork_compliance", title="外部合规问题", status="已确认")

    persist_pipeline_issues(db, report.id, [{
        "issue_source": "ai_audit", "element_type": "text", "section": "sec_2",
        "title": "重建后文字问题", "severity": "warning", "description": "重建描述",
    }], mode="replace")
    db.flush()

    rows = db.query(AuditIssue).filter(AuditIssue.report_id == report.id).all()
    by_title = {row.title: row for row in rows}
    assert set(by_title) == {"重建后文字问题", "外部合规问题"}
    assert by_title["外部合规问题"].id == external.id
    assert by_title["外部合规问题"].status == "已确认"
    assert by_title["外部合规问题"].issue_source == "huaanwork_compliance"
    # replace 契约：自有来源（含 rule / banned_word / 已确认 ai_audit）全部物理重建
    assert db.query(AuditIssue).filter_by(report_id=report.id, issue_source="rule").count() == 0
    assert db.query(AuditIssue).filter_by(report_id=report.id, issue_source="banned_word").count() == 0


def test_explicit_scopes_keep_rule_rows_pending(db):
    """显式 scopes 下 rule 不属于任何通道作用域：即使所有通道都执行也不消除。"""
    report = seed_report(db, seed_fund(db, code="040102"))
    rule_row = seed_issue(db, report, issue_source="rule", title="规则问题")

    persist_pipeline_issues(
        db, report.id, [], mode="diff",
        executed_scopes={"u": True, "b": True, "banned_words": True, "c": True},
    )
    db.flush()
    assert rule_row.status == "待处理"


def test_none_scopes_keep_whole_owned_elimination_without_touching_external(db):
    """executed_scopes=None 保持旧的全自有来源消除语义；外来/NULL 来源仍 fail-safe。"""
    report = seed_report(db, seed_fund(db, code="040103"))
    rule_row = seed_issue(db, report, issue_source="rule", title="规则问题")
    banned_row = seed_issue(db, report, issue_source="banned_word", title="禁用词：稳赚", description="命中禁用词「稳赚」：旧扫描")
    legacy_banned = seed_issue(db, report, issue_source="ai_audit", title="禁用词：保本", description="命中禁用词「保本」：旧扫描")
    external = seed_issue(db, report, issue_source="channel_l", title="技能问题")
    null_row = seed_issue(db, report, issue_source=None, title="历史 NULL 来源")

    persist_pipeline_issues(db, report.id, [], mode="diff")
    db.flush()
    assert rule_row.status == "已消除"
    assert banned_row.status == "已消除"
    assert legacy_banned.status == "已消除"
    assert external.status == "待处理"
    assert null_row.status == "待处理"


def test_u_scope_eliminates_only_channel_u_data_validator_rows(db):
    report = seed_report(db, seed_fund(db, code="040104"))
    u_row = seed_issue(db, report, issue_source="data_validator", title="[提取缺失] 应采集表未找到：6.4.7 债券投资收益项目构成")
    b_row = seed_issue(db, report, issue_source="data_validator", title="DB 跨期校验失败")
    text_row = seed_issue(db, report, issue_source="ai_audit", title="文字表述不当")

    persist_pipeline_issues(
        db, report.id, [], mode="diff",
        executed_scopes={"u": True, "b": False, "banned_words": False, "c": False},
    )
    db.flush()
    assert u_row.status == "已消除"
    assert b_row.status == "待处理"
    assert text_row.status == "待处理"


def test_b_scope_eliminates_only_non_channel_u_rows(db):
    report = seed_report(db, seed_fund(db, code="040105"))
    u_row = seed_issue(db, report, issue_source="data_validator", title="数据稽核：当期勾稽 · UFA-306")
    b_row = seed_issue(db, report, issue_source="data_validator", title="DB 跨期校验失败")

    persist_pipeline_issues(
        db, report.id, [], mode="diff",
        executed_scopes={"u": False, "b": True, "banned_words": False, "c": False},
    )
    db.flush()
    assert u_row.status == "待处理"
    assert b_row.status == "已消除"


def test_c_scope_eliminates_ai_audit_but_never_banned_rows(db):
    report = seed_report(db, seed_fund(db, code="040106"))
    text_row = seed_issue(db, report, issue_source="ai_audit", title="文字表述不当", description="普通 LLM 问题")
    legacy_banned = seed_issue(db, report, issue_source="ai_audit", title="禁用词：保本", description="命中禁用词「保本」：旧扫描")
    banned_row = seed_issue(db, report, issue_source="banned_word", title="禁用词：稳赚", description="命中禁用词「稳赚」：旧扫描")

    persist_pipeline_issues(
        db, report.id, [], mode="diff",
        executed_scopes={"u": False, "b": False, "banned_words": False, "c": True},
    )
    db.flush()
    assert text_row.status == "已消除"
    # 旧禁用词没有「无视 new_keys / 越权消除」的例外：禁用词扫描未执行时保持待处理
    assert legacy_banned.status == "待处理"
    assert banned_row.status == "待处理"


# ---------- run_audit_pipeline 端到端留存（规格 §6 #1 / G4-1） ----------


@pytest.fixture
def snapshot_with_baoben(monkeypatch):
    """快照禁用词注入「保本」：内置快照只有「保证」「稳赚」。"""
    from dataclasses import replace

    base = text_audit_config_service.get_builtin_snapshot()

    def fake_get_snapshot(report_type):
        return replace(
            base,
            banned_words=(
                BannedWordItem("保本", "保本", "绝对化收益承诺用语，禁止使用", 1),
            ),
        )

    monkeypatch.setattr(text_audit_config_service, "get_snapshot", fake_get_snapshot)


def _cached_docx_sections(report):
    """按 Task 3 双标题 DOCX 的真实解析结果构造 audit_only 复用的 sections。"""
    structured = preprocess_docx(report.file_url, report_id=str(report.id))
    return [
        {
            "id": section.id,
            "title": section.title,
            "full_text": section.full_text,
            "paragraphs": [{"text": p.text} for p in section.paragraphs],
        }
        for section in structured.sections
    ]


@pytest.mark.parametrize("audit_only", [True, False])
async def test_zero_llm_rerun_scoped_diff_retains_skipped_channel_rows(
    audit_only, db, monkeypatch, prepared_report, bind_pipeline_db,
    stub_numeric_channels, snapshot_with_baoben,
):
    _ban_llm_and_network(monkeypatch)
    monkeypatch.setattr(audit_pipeline.settings, "SERVER_ZERO_LLM_MODE", True)
    monkeypatch.setattr(audit_pipeline.settings, "LLM_API_KEY", "sk-nonempty")

    report = prepared_report
    legacy_text = seed_issue(db, report, issue_source="ai_audit", title="文字表述不当", description="普通 LLM 问题", status="待处理")
    legacy_banned = seed_issue(db, report, issue_source="ai_audit", title="禁用词：保本", description="命中禁用词「保本」：旧扫描", status="待处理")
    channel_b = seed_issue(db, report, issue_source="data_validator", title="DB 跨期校验失败", description="旧通道 B", status="待处理")
    confirmed_db = seed_issue(db, report, issue_source="data_validator", title="DB 已确认校验", description="人工已确认", status="已确认")
    confirmed_text = seed_issue(db, report, issue_source="ai_audit", title="已确认文字问题", description="人工已确认", status="已确认")

    if audit_only:
        # audit_only 复用旧 sections：必须先有 sections + source_format，否则会重解析换掉 parsed_structure
        report.parsed_structure = {
            "sections": _cached_docx_sections(report),
            "source_format": "docx",
            "extracted_data": {"legacy": "must-not-run-channel-b"},
        }
    else:
        report.parsed_structure = None
    db.commit()

    await audit_pipeline.run_audit_pipeline(
        "task-scoped-diff", str(report.id), str(report.sessions[0].id),
        audit_only=audit_only,
    )

    db.refresh(legacy_text)
    db.refresh(legacy_banned)
    db.refresh(channel_b)
    db.refresh(confirmed_db)
    db.refresh(confirmed_text)

    # 旧禁用词 -> 已消除，并新增一条 banned_word
    assert legacy_banned.status == "已消除"
    banned_rows = (
        db.query(AuditIssue)
        .filter_by(report_id=report.id, issue_source="banned_word")
        .all()
    )
    assert len(banned_rows) == 1
    assert banned_rows[0].id != legacy_banned.id
    assert banned_rows[0].title == "禁用词：保本"

    # 跳过通道 C/B 的存量待处理行保持不动
    assert legacy_text.status == "待处理"
    assert channel_b.status == "待处理"
    # 已人工确认的行永不触碰
    assert confirmed_db.status == "已确认"
    assert confirmed_text.status == "已确认"

    # 通道 U 执行一次；通道 B 在零 LLM 下绝不执行
    assert stub_numeric_channels["u"] == 1
    assert stub_numeric_channels["b"] == 0
