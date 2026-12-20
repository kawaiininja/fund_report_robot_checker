"""Phase 1a Task 7: 外部回写引擎测试。

覆盖：Redis 锁冲突、系统复活（不经用户状态机）、人工状态行保护、
待处理行幂等更新、同批重复、七类拒绝、显式 UUID、原子消除边界、
section_title 落位、Redis 降级行锁、工作台深链接与审计日志脱敏。
"""

import json
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from app.core.config import settings
from app.models.models import AuditIssue, AuditLog
from app.schemas.integration import ExternalIssuesWriteRequest
from app.services.external_issue_writer import (
    HUMAN_PRESERVED_STATUSES,
    ConcurrentWriteError,
    compute_external_dedupe_key,
    write_external_issues,
)
from tests.conftest import seed_fund, seed_issue, seed_report, seed_user

SECTION_TEXT = "本基金力争为投资者实现稳健收溢的目标，过往业绩不预示未来表现。"
QUOTE = "本基金力争为投资者实现稳健收溢的目标"
# 已不在 SECTION_TEXT 中的引用：用于构造「确已解决、可消除」的旧行。
RESOLVED_QUOTE = "上一版已删除的旧披露语句"

DEFAULT_ITEM = {
    "external_key": "typo-sec1-001",
    "section_id": "sec_1",
    "severity": "warning",
    "category": "错别字",
    "title": "稳健收溢",
    "quote": QUOTE,
    "original": "收溢",
    "suggestion": "将收溢改为收益",
    "description": "收益误写为收溢",
    "confidence": 0.98,
}


@pytest.fixture
def report(db):
    report = seed_report(db, seed_fund(db), report_type="年报")
    report.parsed_structure = {"sections": [{
        "id": "sec_1", "title": "管理人报告", "level": 1,
        "full_text": SECTION_TEXT,
    }]}
    db.commit()
    return report


@pytest.fixture
def reviewer(db):
    return seed_user(db, username="external-reviewer", role="reviewer", allowed_fund_codes=None)


@pytest.fixture
def request_payload():
    return ExternalIssuesWriteRequest(
        issue_source="huaanwork_typo", sync_mode="diff", scanned_section_ids=["sec_1"],
        agent_run_ref="team-test",
        issues=[dict(DEFAULT_ITEM)],
    )


@pytest.fixture
def eliminated_issue(db, report, reviewer, request_payload):
    item = request_payload.issues[0]
    issue = seed_issue(
        db, report, issue_source="huaanwork_typo", title=item["title"],
        description="旧问题", status="已消除",
    )
    issue.section = "sec_1"
    issue.highlight_pos = {"externalKey": compute_external_dedupe_key(
        item["section_id"], item["quote"], item["title"], item["external_key"],
    )}
    issue.handler = reviewer.id
    issue.handled_at = datetime.now(timezone.utc)
    db.commit()
    return issue


@pytest.fixture(autouse=True)
def fake_redis_available(monkeypatch):
    fake = SimpleNamespace(set=lambda *args, **kwargs: "OK", eval=lambda *args, **kwargs: 1)
    monkeypatch.setattr("app.services.external_issue_writer.get_redis", lambda: fake)
    return fake


@pytest.fixture
def fake_redis_busy(monkeypatch):
    fake = SimpleNamespace(set=lambda *args, **kwargs: None)
    monkeypatch.setattr("app.services.external_issue_writer.get_redis", lambda: fake)
    return fake


def _payload(issues=None, **overrides):
    data = {
        "issue_source": "huaanwork_typo",
        "sync_mode": "diff",
        "scanned_section_ids": ["sec_1"],
        "agent_run_ref": "team-test",
        "issues": issues if issues is not None else [dict(DEFAULT_ITEM)],
    }
    data.update(overrides)
    return ExternalIssuesWriteRequest(**data)


def _write(db, report, reviewer, payload):
    return write_external_issues(
        db, report=report, user=reviewer, api_key=None,
        req=payload, ip_address="127.0.0.1",
    )


def _seed_matched(db, report, item, *, status, description="旧正文", title=None):
    issue = seed_issue(
        db, report, issue_source="huaanwork_typo", title=title or item["title"],
        description=description, status=status,
    )
    issue.section = item["section_id"]
    issue.highlight_pos = {"externalKey": compute_external_dedupe_key(
        item["section_id"], item["quote"], title or item["title"], item["external_key"],
    )}
    db.commit()
    return issue


# ---------------------------------------------------------------------------
# 锁 / 复活 / 人工保护
# ---------------------------------------------------------------------------


def test_eliminated_external_issue_reopens_in_place_without_user_state_machine(
    db, report, reviewer, eliminated_issue, request_payload, monkeypatch
):
    monkeypatch.setattr(
        "app.routers.issues.validate_status_transition",
        lambda *args: (_ for _ in ()).throw(AssertionError("user state machine must not be called")),
    )
    result = write_external_issues(
        db, report=report, user=reviewer, api_key=None,
        req=request_payload, ip_address="127.0.0.1",
    )
    assert result.reopened == 1
    assert result.created == 0
    assert eliminated_issue.status == "待处理"
    assert eliminated_issue.handler is None
    assert eliminated_issue.handled_at is None
    assert eliminated_issue.highlight_pos["quote"] == request_payload.issues[0]["quote"]


def test_redis_lock_conflict_returns_domain_error(db, report, reviewer, request_payload, fake_redis_busy):
    with pytest.raises(ConcurrentWriteError):
        write_external_issues(
            db, report=report, user=reviewer, api_key=None,
            req=request_payload, ip_address="127.0.0.1",
        )


def test_reopened_row_gets_section_title_and_no_duplicate_row(
    db, report, reviewer, eliminated_issue, request_payload
):
    result = _write(db, report, reviewer, request_payload)
    assert result.reopened == 1
    db.refresh(eliminated_issue)
    assert eliminated_issue.section_title == "管理人报告"
    assert eliminated_issue.section == "sec_1"
    rows = db.query(AuditIssue).filter_by(report_id=report.id, issue_source="huaanwork_typo").all()
    assert len(rows) == 1


def test_human_preserved_rows_keep_body_and_status(db, report, reviewer, request_payload):
    item = request_payload.issues[0]
    preserved = _seed_matched(
        db, report, item, status="已确认", description="人工已确认的问题正文",
    )
    preserved.ai_suggestion = "人工意见"
    db.commit()

    result = _write(db, report, reviewer, request_payload)
    assert result.preserved_handled == 1
    assert result.created == 0
    assert result.updated == 0
    assert result.reopened == 0

    db.refresh(preserved)
    assert preserved.status == "已确认"
    assert preserved.description == "人工已确认的问题正文"
    assert preserved.ai_suggestion == "人工意见"


def test_legacy_handled_status_fails_safe(db, report, reviewer, request_payload):
    item = request_payload.issues[0]
    legacy = _seed_matched(db, report, item, status="已处理", description="历史已处理正文")

    result = _write(db, report, reviewer, request_payload)
    assert result.preserved_handled == 1
    assert result.created == 0
    db.refresh(legacy)
    assert legacy.status == "已处理"
    assert legacy.description == "历史已处理正文"


def test_preserved_statuses_are_derived_from_valid_statuses():
    assert HUMAN_PRESERVED_STATUSES == frozenset(
        {"已确认", "已驳回", "已忽略", "已修订", "已关闭"}
    )


# ---------------------------------------------------------------------------
# 待处理行更新 / 幂等描述
# ---------------------------------------------------------------------------


def test_pending_row_is_updated_in_place(db, report, reviewer, request_payload):
    item = request_payload.issues[0]
    existing = _seed_matched(db, report, item, status="待处理", description="旧描述")

    result = _write(db, report, reviewer, request_payload)
    assert result.updated == 1
    assert result.created == 0

    db.refresh(existing)
    assert existing.status == "待处理"
    assert existing.section == "sec_1"
    assert existing.section_title == "管理人报告"
    assert existing.severity == "warning"
    assert existing.description == f"{item['description']}\n原文引用: {item['quote']}"
    assert existing.ai_suggestion == item["suggestion"]
    assert existing.highlight_pos["quote"] == item["quote"]
    assert existing.highlight_pos["externalKey"] == item["external_key"]
    assert "startOffset" in existing.highlight_pos
    assert "endOffset" in existing.highlight_pos
    assert db.query(AuditIssue).filter_by(report_id=report.id, issue_source="huaanwork_typo").count() == 1


def test_description_appends_quote_exactly_once_across_reruns(db, report, reviewer, request_payload):
    _write(db, report, reviewer, request_payload)
    result = _write(db, report, reviewer, request_payload)
    assert result.updated == 1
    row = db.query(AuditIssue).filter_by(report_id=report.id, issue_source="huaanwork_typo").one()
    assert row.description.count("原文引用:") == 1
    assert row.description == f"收益误写为收溢\n原文引用: {QUOTE}"


def test_empty_description_has_no_leading_newline(db, report, reviewer):
    payload = _payload(issues=[{**DEFAULT_ITEM, "description": ""}])
    result = _write(db, report, reviewer, payload)
    assert result.created == 1
    row = db.query(AuditIssue).filter_by(report_id=report.id, issue_source="huaanwork_typo").one()
    assert row.description == f"原文引用: {QUOTE}"


# ---------------------------------------------------------------------------
# 批次去重与字段校验
# ---------------------------------------------------------------------------


def test_duplicate_in_batch_keeps_first_only(db, report, reviewer):
    payload = _payload(issues=[dict(DEFAULT_ITEM), dict(DEFAULT_ITEM)])
    result = _write(db, report, reviewer, payload)
    assert result.created == 1
    assert len(result.rejected) == 1
    assert result.rejected[0]["index"] == 1
    assert result.rejected[0]["reason"] == "duplicate_in_batch"
    assert db.query(AuditIssue).filter_by(report_id=report.id, issue_source="huaanwork_typo").count() == 1


def test_keyed_and_unkeyed_twins_update_existing_row_only_once(db, report, reviewer):
    keyed = dict(DEFAULT_ITEM)
    unkeyed = dict(DEFAULT_ITEM)
    unkeyed.pop("external_key")
    existing = _seed_matched(db, report, keyed, status="待处理")
    existing.highlight_pos = {**existing.highlight_pos, "quote": keyed["quote"]}
    db.commit()

    result = _write(db, report, reviewer, _payload(issues=[keyed, unkeyed]))

    assert result.updated == 1
    assert result.created == 0
    assert len(result.issues) == 1
    assert len(result.rejected) == 1
    assert result.rejected[0]["reason"] == "duplicate_in_batch"
    assert db.query(AuditIssue).filter_by(report_id=report.id).count() == 1


def test_keyed_and_unkeyed_twins_create_only_one_row(db, report, reviewer):
    keyed = dict(DEFAULT_ITEM)
    unkeyed = dict(DEFAULT_ITEM)
    unkeyed.pop("external_key")

    result = _write(db, report, reviewer, _payload(issues=[keyed, unkeyed]))

    assert result.created == 1
    assert result.updated == 0
    assert len(result.issues) == 1
    assert len(result.rejected) == 1
    assert result.rejected[0]["reason"] == "duplicate_in_batch"
    assert db.query(AuditIssue).filter_by(report_id=report.id).count() == 1


@pytest.mark.parametrize("mutate", [
    pytest.param(lambda item: item.pop("section_id"), id="missing-section-id"),
    pytest.param(lambda item: item.__setitem__("section_id", 123), id="non-str-section-id"),
    pytest.param(lambda item: item.__setitem__("section_id", ""), id="empty-section-id"),
    pytest.param(lambda item: item.__setitem__("section_id", "s" * 101), id="long-section-id"),
    pytest.param(lambda item: item.__setitem__("severity", "critical"), id="bad-severity"),
    pytest.param(lambda item: item.pop("title"), id="missing-title"),
    pytest.param(lambda item: item.__setitem__("title", ""), id="empty-title"),
    pytest.param(lambda item: item.__setitem__("title", "t" * 501), id="long-title"),
    pytest.param(lambda item: item.pop("quote"), id="missing-quote"),
    pytest.param(lambda item: item.__setitem__("quote", 123), id="non-str-quote"),
    pytest.param(lambda item: item.__setitem__("quote", "q" * 5001), id="long-quote"),
    pytest.param(lambda item: item.pop("description"), id="missing-description"),
    pytest.param(lambda item: item.__setitem__("description", None), id="null-description"),
    pytest.param(lambda item: item.__setitem__("description", "d" * 10001), id="long-description"),
    pytest.param(lambda item: item.__setitem__("category", 5), id="non-str-category"),
    pytest.param(lambda item: item.__setitem__("category", "c" * 51), id="long-category"),
    pytest.param(lambda item: item.__setitem__("external_key", "k" * 129), id="long-external-key"),
    pytest.param(lambda item: item.__setitem__("suggestion", "s" * 5001), id="long-suggestion"),
    pytest.param(lambda item: item.__setitem__("original", "o" * 2001), id="long-original"),
    pytest.param(lambda item: item.__setitem__("confidence", True), id="bool-confidence"),
    pytest.param(lambda item: item.__setitem__("confidence", 1.2), id="confidence-above-range"),
    pytest.param(lambda item: item.__setitem__("confidence", -0.1), id="confidence-below-range"),
    pytest.param(lambda item: item.__setitem__("confidence", "0.9"), id="string-confidence"),
])
def test_invalid_fields_are_rejected_without_insert(db, report, reviewer, mutate):
    item = dict(DEFAULT_ITEM)
    mutate(item)
    result = _write(db, report, reviewer, _payload(issues=[item]))
    assert result.created == 0
    assert result.updated == 0
    assert len(result.rejected) == 1
    assert result.rejected[0]["index"] == 0
    assert result.rejected[0]["reason"] == "invalid_field"
    assert db.query(AuditIssue).filter_by(report_id=report.id).count() == 0


@pytest.mark.parametrize("section_id,quote,original,source,reason", [
    ("sec_missing", QUOTE, "收溢", "huaanwork_typo", "section_not_found"),
    ("sec_1", "太短", "太短", "huaanwork_typo", "quote_too_short"),
    ("sec_1", "本基金保证绝对收益", "绝对收益", "huaanwork_typo", "dropped_quote_mismatch"),
    ("sec_1", QUOTE, None, "huaanwork_typo", "original_missing"),
    ("sec_1", QUOTE, "", "huaanwork_typo", "original_missing"),
    ("sec_1", QUOTE, "绝对收益", "huaanwork_typo", "original_not_in_quote"),
    ("sec_1", QUOTE, "绝对收益", "huaanwork_compliance", "original_not_in_quote"),
])
def test_quote_gate_rejections_do_not_insert(db, report, reviewer, section_id, quote, original, source, reason):
    item = {**DEFAULT_ITEM, "section_id": section_id, "quote": quote, "original": original}
    result = _write(db, report, reviewer, _payload(issues=[item], issue_source=source))
    assert result.created == 0
    assert len(result.rejected) == 1
    assert result.rejected[0]["reason"] == reason
    assert result.rejected[0]["external_key"] == DEFAULT_ITEM["external_key"]
    assert db.query(AuditIssue).filter_by(report_id=report.id).count() == 0


def test_compliance_source_allows_missing_original(db, report, reviewer):
    item = {**DEFAULT_ITEM, "external_key": "compliance-sec1-001"}
    item.pop("original")
    result = _write(db, report, reviewer, _payload(issues=[item], issue_source="huaanwork_compliance"))
    assert result.created == 1
    row = db.query(AuditIssue).filter_by(issue_source="huaanwork_compliance").one()
    assert row.highlight_pos["original"] is None


def test_compliance_whitespace_original_is_normalized_to_none(db, report, reviewer):
    item = {**DEFAULT_ITEM, "original": "   "}
    result = _write(db, report, reviewer, _payload(issues=[item], issue_source="huaanwork_compliance"))
    assert result.created == 1
    row = db.query(AuditIssue).filter_by(issue_source="huaanwork_compliance").one()
    assert row.highlight_pos["original"] is None


def test_section_id_is_trimmed_before_matching_and_persistence(db, report, reviewer):
    item = {**DEFAULT_ITEM, "section_id": " sec_1 "}
    result = _write(db, report, reviewer, _payload(issues=[item]))
    assert result.created == 1
    assert result.rejected == []
    row = db.query(AuditIssue).filter_by(report_id=report.id).one()
    assert row.section == "sec_1"
    assert row.highlight_pos["nodeId"] == "sec_1"


def test_scanned_section_ids_are_trimmed_before_stale_elimination(db, report, reviewer):
    stale = seed_issue(
        db, report, issue_source="huaanwork_typo", title="旧问题",
        description="旧问题", status="待处理",
    )
    stale.section = "sec_1"
    stale.highlight_pos = {"quote": RESOLVED_QUOTE}
    db.commit()

    result = _write(
        db, report, reviewer,
        _payload(scanned_section_ids=[" sec_1 "]),
    )

    assert result.eliminated == 1
    db.refresh(stale)
    assert stale.status == "已消除"


# ---------------------------------------------------------------------------
# 显式 UUID / 原子消除 / 复活保护
# ---------------------------------------------------------------------------


def test_created_issue_gets_explicit_uuid_fields_and_section_title(db, report, reviewer, request_payload):
    item = request_payload.issues[0]
    result = _write(db, report, reviewer, request_payload)
    assert result.created == 1
    entry = result.issues[0]
    assert entry["action"] == "created"
    assert entry["index"] == 0
    assert entry["external_key"] == item["external_key"]
    parsed_id = uuid.UUID(entry["issue_id"])
    assert entry["issue_id"] != "None"

    row = db.query(AuditIssue).filter_by(report_id=report.id, issue_source="huaanwork_typo").one()
    assert row.id == parsed_id
    assert row.status == "待处理"
    assert row.section == "sec_1"
    assert row.section_title == "管理人报告"
    assert row.element_type == "text"
    assert row.ai_suggestion == item["suggestion"]
    assert row.highlight_pos["type"] == "text"
    assert row.highlight_pos["nodeId"] == "sec_1"
    assert row.highlight_pos["quote"] == item["quote"]
    assert row.highlight_pos["original"] == item["original"]
    assert row.highlight_pos["category"] == item["category"]
    assert row.highlight_pos["externalKey"] == item["external_key"]
    assert row.highlight_pos["dedupeKey"] == item["external_key"]
    assert row.highlight_pos["agentRunRef"] == "team-test"
    assert row.highlight_pos["confidence"] == 0.98
    assert "startOffset" in row.highlight_pos
    assert "endOffset" in row.highlight_pos


def test_atomic_elimination_only_touches_scanned_pending_rows(db, report, reviewer, request_payload):
    stale = seed_issue(db, report, issue_source="huaanwork_typo", title="上次扫描的旧问题",
                       description="旧问题", status="待处理")
    stale.section = "sec_1"
    stale.highlight_pos = {"quote": RESOLVED_QUOTE}
    preserved = seed_issue(db, report, issue_source="huaanwork_typo", title="人工已确认的旧问题",
                           description="人工", status="已确认")
    preserved.section = "sec_1"
    unscanned = seed_issue(db, report, issue_source="huaanwork_typo", title="未扫描章节的问题",
                           description="未扫描", status="待处理")
    unscanned.section = "sec_9"
    db.commit()

    result = _write(db, report, reviewer, request_payload)
    assert result.created == 1
    assert result.eliminated == 1

    db.refresh(stale)
    db.refresh(preserved)
    db.refresh(unscanned)
    assert stale.status == "已消除"
    assert preserved.status == "已确认"
    assert unscanned.status == "待处理"


def test_empty_scanned_sections_skips_elimination(db, report, reviewer):
    stale = seed_issue(db, report, issue_source="huaanwork_typo", title="旧问题",
                       description="旧问题", status="待处理")
    stale.section = "sec_1"
    db.commit()
    result = _write(db, report, reviewer, _payload(scanned_section_ids=[]))
    assert result.created == 1
    assert result.eliminated == 0
    db.refresh(stale)
    assert stale.status == "待处理"


def test_revived_row_is_not_eliminated_by_the_same_batch(db, report, reviewer, eliminated_issue, request_payload):
    stale = seed_issue(db, report, issue_source="huaanwork_typo", title="另一个未再检出的问题",
                       description="旧问题", status="待处理")
    stale.section = "sec_1"
    stale.highlight_pos = {"quote": RESOLVED_QUOTE}
    db.commit()

    result = _write(db, report, reviewer, request_payload)
    assert result.reopened == 1
    assert result.created == 0
    assert result.eliminated == 1

    # synchronize_session=False：断言前先 refresh
    db.refresh(eliminated_issue)
    db.refresh(stale)
    assert eliminated_issue.status == "待处理"
    assert stale.status == "已消除"


# ---------------------------------------------------------------------------
# 完整性守卫：声明已扫不等于可消除
# ---------------------------------------------------------------------------


def _seed_stale_with_quote(db, report, quote, *, title="未再检出的旧问题", external_key="typo-sec1-stale"):
    stale = seed_issue(
        db, report, issue_source="huaanwork_typo", title=title,
        description="旧问题", status="待处理",
    )
    stale.section = "sec_1"
    stale.highlight_pos = {"quote": quote, "externalKey": external_key}
    db.commit()
    return stale


def test_stale_row_whose_quote_is_still_in_the_section_text_is_not_eliminated(db, report, reviewer):
    stale = _seed_stale_with_quote(db, report, QUOTE)

    result = _write(db, report, reviewer, _payload())

    assert result.created == 1
    assert result.eliminated == 0
    assert result.preserved_stale == 1
    db.refresh(stale)
    assert stale.status == "待处理"


def test_stale_row_whose_quote_left_the_section_text_is_eliminated(db, report, reviewer):
    stale = _seed_stale_with_quote(db, report, RESOLVED_QUOTE)

    result = _write(db, report, reviewer, _payload())

    assert result.eliminated == 1
    assert result.preserved_stale == 0
    db.refresh(stale)
    assert stale.status == "已消除"


def test_stale_row_without_a_verifiable_quote_is_preserved(db, report, reviewer):
    stale = seed_issue(
        db, report, issue_source="huaanwork_typo", title="无引用的旧问题",
        description="旧问题", status="待处理",
    )
    stale.section = "sec_1"
    db.commit()

    result = _write(db, report, reviewer, _payload())

    assert result.eliminated == 0
    assert result.preserved_stale == 1
    db.refresh(stale)
    assert stale.status == "待处理"


def test_audit_log_records_preserved_stale(db, report, reviewer):
    _seed_stale_with_quote(db, report, QUOTE)

    _write(db, report, reviewer, _payload())

    log = db.query(AuditLog).filter_by(action="write_external_issues").one()
    assert log.new_value["preserved_stale"] == 1
    assert log.new_value["eliminated"] == 0


# ---------------------------------------------------------------------------
# Redis 降级 / 工作台 URL / 审计日志 / 提交边界
# ---------------------------------------------------------------------------


def test_redis_unavailable_falls_back_to_db_row_lock(db, report, reviewer, request_payload, monkeypatch):
    def _redis_down():
        raise RuntimeError("redis unavailable")

    monkeypatch.setattr("app.services.external_issue_writer.get_redis", _redis_down)

    lock_calls = []
    monkeypatch.setattr(
        "app.services.external_issue_writer._needs_row_lock", lambda _db: True
    )
    monkeypatch.setattr(
        "app.services.external_issue_writer._lock_report_row",
        lambda _db, report_id: lock_calls.append(report_id),
    )

    result = _write(db, report, reviewer, request_payload)
    assert result.created == 1
    assert lock_calls == [report.id]


def test_sqlite_dialect_skips_row_lock(db, report, reviewer, request_payload, monkeypatch):
    from app.services import external_issue_writer

    assert external_issue_writer._needs_row_lock(db) is False
    lock_calls = []
    monkeypatch.setattr(
        "app.services.external_issue_writer._lock_report_row",
        lambda _db, report_id: lock_calls.append(report_id),
    )
    result = _write(db, report, reviewer, request_payload)
    assert result.created == 1
    assert lock_calls == []


def test_success_response_contains_absolute_workbench_issue_urls(
    db, report, reviewer, request_payload, monkeypatch
):
    monkeypatch.setattr(settings, "INTEGRATION_WEB_BASE_URL", "https://audit.internal.example")
    preserved_item = {**DEFAULT_ITEM, "external_key": "typo-sec1-kept"}
    preserved = _seed_matched(db, report, preserved_item, status="已确认", description="人工正文")
    payload = _payload(issues=[dict(DEFAULT_ITEM), dict(preserved_item)])

    result = _write(db, report, reviewer, payload)
    assert result.created == 1
    assert result.preserved_handled == 1

    created_entry = next(e for e in result.issues if e["action"] == "created")
    preserved_entry = next(e for e in result.issues if e["action"] == "preserved_handled")
    created_row = db.query(AuditIssue).filter_by(report_id=report.id, status="待处理").one()
    assert created_entry["issue_id"] == str(created_row.id)
    assert created_entry["workbench_issue_url"] == (
        f"https://audit.internal.example/audit/{report.id}?issueId={created_row.id}"
    )
    assert preserved_entry["issue_id"] == str(preserved.id)
    assert preserved_entry["workbench_issue_url"] == (
        f"https://audit.internal.example/audit/{report.id}?issueId={preserved.id}"
    )


def test_workbench_issue_url_is_null_when_unconfigured_in_production(
    db, report, reviewer, request_payload, monkeypatch
):
    monkeypatch.setattr(settings, "INTEGRATION_WEB_BASE_URL", "")
    monkeypatch.setattr(settings, "APP_DEBUG", False)
    result = _write(db, report, reviewer, request_payload)
    assert result.created == 1
    assert result.issues[0]["workbench_issue_url"] is None


def test_audit_log_records_key_prefix_only(db, report, reviewer, request_payload):
    api_key = SimpleNamespace(key_prefix="haw_ak_test_prefix", raw_key="haw_ak_super-secret-raw")
    result = write_external_issues(
        db, report=report, user=reviewer, api_key=api_key,
        req=request_payload, ip_address="127.0.0.1",
    )
    assert result.created == 1
    db.flush()  # conftest sessionmaker autoflush=False：查询前显式 flush 审计日志
    log = db.query(AuditLog).filter_by(action="write_external_issues").one()
    assert log.target_type == "report"
    assert log.target_id == str(report.id)
    assert log.new_value["key_prefix"] == "haw_ak_test_prefix"
    assert log.new_value["issue_source"] == "huaanwork_typo"
    assert log.new_value["created"] == 1
    assert log.new_value["updated"] == 0
    assert log.new_value["reopened"] == 0
    assert log.new_value["preserved_handled"] == 0
    assert log.new_value["eliminated"] == 0
    assert "haw_ak_super-secret-raw" not in json.dumps(log.new_value, ensure_ascii=False)


def test_commit_happens_before_lock_release(
    db, report, reviewer, request_payload, monkeypatch, fake_redis_available,
):
    """FR-M17a：commit 固定在 write_external_issues 内、同一 Redis 锁内完成，
    锁释放（eval delete）必然发生在 commit 之后。"""
    events = []
    original_commit = db.commit
    monkeypatch.setattr(db, "commit", lambda: (events.append("commit"), original_commit()))
    fake_redis_available.eval = lambda *args, **kwargs: events.append("release")

    _write(db, report, reviewer, request_payload)
    assert events[0] == "commit"
    assert events[-1] == "release"


def test_audit_log_failure_rolls_back_and_releases_lock(db, report, reviewer, request_payload, monkeypatch, fake_redis_available):
    releases = []
    fake_redis_available.eval = lambda *args, **kwargs: releases.append(args)

    def _boom(*args, **kwargs):
        raise RuntimeError("log write failed")

    monkeypatch.setattr("app.services.external_issue_writer.log_action", _boom)
    with pytest.raises(RuntimeError):
        _write(db, report, reviewer, request_payload)
    assert releases, "Redis 锁必须在 finally 中释放"
    assert db.query(AuditIssue).filter_by(report_id=report.id).count() == 0


# ---------------------------------------------------------------------------
# 批次契约 / 去重键
# ---------------------------------------------------------------------------


def test_batch_contract_limits_reject_at_envelope_level():
    with pytest.raises(ValidationError):
        _payload(issues=[dict(DEFAULT_ITEM) for _ in range(501)])
    with pytest.raises(ValidationError):
        _payload(agent_run_ref="r" * 129)
    with pytest.raises(ValidationError):
        _payload(sync_mode="replace")
    with pytest.raises(ValidationError):
        _payload(issue_source="huaanwork_other")


def test_compute_external_dedupe_key_prefers_stripped_external_key():
    assert compute_external_dedupe_key("sec_1", QUOTE, "标题", "  custom-key  ") == "custom-key"


def test_compute_external_dedupe_key_is_stable_and_normalized():
    first = compute_external_dedupe_key("sec_1", "本基金力争\n为投资者", "标题")
    second = compute_external_dedupe_key("sec_1", "本基金力争 为投资者", "标题")
    assert first == second
    assert len(first) == 16
    assert compute_external_dedupe_key("sec_2", "本基金力争 为投资者", "标题") != first


def test_oversized_raw_external_key_truncated_and_large_batch_capped_to_24kib(
    db, report, reviewer,
):
    from app.services.integration_service import MAX_PAYLOAD_BYTES, integration_response_size

    oversized_key_payload = _payload(issues=[{**DEFAULT_ITEM, "external_key": "k" * 30_000}])
    rejected_result = _write(db, report, reviewer, oversized_key_payload)
    assert rejected_result.created == 0
    assert rejected_result.rejected[0]["reason"] == "invalid_field"
    assert len(rejected_result.rejected[0]["external_key"]) == 128
    assert integration_response_size(rejected_result.model_dump()) <= MAX_PAYLOAD_BYTES

    batch_items = [
        {**DEFAULT_ITEM, "external_key": f"batch-key-{idx:04d}", "title": f"稳健收溢-{idx}"}
        for idx in range(150)
    ]
    batch_result = _write(db, report, reviewer, _payload(issues=batch_items))
    assert batch_result.created == 150
    assert batch_result.truncated is True
    assert len(batch_result.issues) < 150
    assert integration_response_size(batch_result.model_dump()) <= MAX_PAYLOAD_BYTES
    assert db.query(AuditIssue).filter_by(report_id=report.id).count() == 150
