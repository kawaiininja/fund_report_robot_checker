"""Phase 1b Task 5：健康 #1 扩展、证据包 #10、每日简报 #12 契约测试。"""

from datetime import datetime
from types import SimpleNamespace

import pytest

from app.core.config import settings
from app.models.models import (
    RuleVersion,
    SystemConfig,
    UFAExtractionRun,
    UFAFieldValue,
    UFAReconciliationResult,
    UFAReconciliationRun,
    UnifiedRule,
)
from app.services import integration_service
from app.services.integration_service import integration_response_size
from app.services.prompt_assembler import BannedWordItem, TextAuditSnapshot
from tests.conftest import (
    seed_audit_session,
    seed_fund,
    seed_issue,
    seed_report,
    seed_user,
)

HEALTH = "/api/v1/integration/health"
EVIDENCE = "/api/v1/integration/evidence-pack"
BRIEF = "/api/v1/integration/brief/daily"


# ---------------------------------------------------------------------------
# 端点 #1：健康检查扩展字段
# ---------------------------------------------------------------------------


def _word(code: str) -> BannedWordItem:
    return BannedWordItem(code=code, name=code, content=f"{code}-原因")


def _snapshot(words: list[BannedWordItem]) -> TextAuditSnapshot:
    return TextAuditSnapshot(
        report_type="", revision=0, dimensions=(), section_requirements=(),
        banned_words=tuple(words),
    )


def test_health_reports_full_contract(api_key_client, monkeypatch):
    from app.services import scanner as scanner_module

    monkeypatch.setattr(settings, "SERVER_ZERO_LLM_MODE", False)
    monkeypatch.setattr(settings, "SCAN_WATCH_DIR", "")
    monkeypatch.setattr(scanner_module, "_scanner", None)
    monkeypatch.setattr(scanner_module, "_scan_task", None)
    monkeypatch.setattr(
        "app.services.ufa.rules_manager.get_ufa_rules_manager",
        lambda: SimpleNamespace(status=lambda: {
            "loaded": True,
            "reconciliation_current": 5,
            "reconciliation_cross": 3,
            "reconciliation_audit_report": 2,
            "reconciliation_accounting": 7,
        }),
    )

    response = api_key_client.get(HEALTH)

    assert response.status_code == 200
    result = response.json()["result"]
    assert set(result) == {
        "llm_mode", "ufa_rules_count", "ruleset_revision", "banned_words_count",
        "banned_words_enabled", "scanner_configured", "scanner_running",
    }
    assert result["llm_mode"] == "standard"
    assert result["ufa_rules_count"] == 17
    assert result["ruleset_revision"] == 0
    # 空库：三快照均兜底内置（保证/稳赚），按 (code,name,content) 去重后仍为 2
    assert result["banned_words_count"] == 2
    assert result["banned_words_enabled"] is True
    assert result["scanner_configured"] is False
    assert result["scanner_running"] is False


def test_ufa_rules_count_sums_four_reconciliations_and_defaults_unloaded():
    assert integration_service._ufa_rules_count({
        "reconciliation_current": 5,
        "reconciliation_cross": 3,
        "reconciliation_audit_report": 2,
        "reconciliation_accounting": 7,
    }) == 17
    # 未加载态只有 loaded/rules_dir/builtin_rules → 四键缺省按 0
    assert integration_service._ufa_rules_count(
        {"loaded": False, "rules_dir": None, "builtin_rules": 4}
    ) == 0


def test_banned_words_count_dedupes_three_snapshots(db, monkeypatch):
    from app.services import text_audit_config_service as config_service

    seen: list[str] = []

    def fake_build(db_arg, canonical):
        seen.append(canonical)
        return {
            "annual": _snapshot([_word("保证"), _word("稳赚")]),
            "semi": _snapshot([_word("保证"), _word("收益翻倍")]),
            "quarterly": _snapshot([_word("稳赚")]),
        }[canonical]

    monkeypatch.setattr(config_service, "_build_snapshot", fake_build)
    monkeypatch.setattr(
        config_service, "get_snapshot",
        lambda *args, **kwargs: (_ for _ in ()).throw(
            AssertionError("健康检查不得调用 get_snapshot")
        ),
    )

    assert integration_service._banned_words_count(db) == 3
    assert seen == ["annual", "semi", "quarterly"]


def test_banned_words_count_falls_back_to_builtin_without_dimensions(db, monkeypatch):
    from app.services import text_audit_config_service as config_service

    monkeypatch.setattr(
        config_service, "_build_snapshot", lambda db_arg, canonical: None
    )
    builtin = config_service.get_builtin_snapshot()
    expected = {(w.code, w.name, w.content) for w in builtin.banned_words}
    assert integration_service._banned_words_count(db) == len(expected)


def test_banned_words_enabled_fail_open_system_config(db):
    assert integration_service._banned_words_enabled(db) is True
    row = SystemConfig(key="audit_channel_banned_words_enabled", value="false")
    db.add(row)
    db.commit()
    assert integration_service._banned_words_enabled(db) is False
    row.value = " FALSE "
    db.commit()
    assert integration_service._banned_words_enabled(db) is False
    row.value = " true "
    db.commit()
    assert integration_service._banned_words_enabled(db) is True


def test_scanner_status_separates_configured_and_running(monkeypatch):
    from app.services import scanner as scanner_module

    monkeypatch.setattr(settings, "SCAN_WATCH_DIR", "")
    monkeypatch.setattr(scanner_module, "_scanner", None)
    monkeypatch.setattr(scanner_module, "_scan_task", None)
    assert integration_service._scanner_status() == {
        "configured": False, "running": False,
    }

    # 已配置但循环未启动 ≠ 停滞；未配置也不是停滞
    monkeypatch.setattr(settings, "SCAN_WATCH_DIR", "/tmp/scan-watch")
    assert integration_service._scanner_status() == {
        "configured": True, "running": False,
    }

    class _AliveTask:
        def done(self) -> bool:
            return False

    monkeypatch.setattr(scanner_module, "_scan_task", _AliveTask())
    assert integration_service._scanner_status() == {
        "configured": True, "running": True,
    }


# ---------------------------------------------------------------------------
# 端点 #10：确定性证据包
# ---------------------------------------------------------------------------


@pytest.fixture
def evidence_report(db):
    return seed_report(db, seed_fund(db, code="040010"), report_type="年报")


def _post_evidence(api_key_client, body):
    return api_key_client.post(EVIDENCE, json=body)


def _seed_extract_run(db, report) -> UFAExtractionRun:
    run = UFAExtractionRun(
        report_id=report.id,
        fund_code=report.fund.code,
        report_type=report.report_type,
        period="2026",
        status="success",
        summary={},
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def _seed_recon_results(
    db, report, extract_run, *, rule_code="G-001", count=1, status="failed",
) -> UFAReconciliationRun:
    run = UFAReconciliationRun(
        extract_run_id=extract_run.id,
        report_id=report.id,
        scope="当期勾稽",
        status="success",
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    for index in range(count):
        db.add(UFAReconciliationResult(
            run_id=run.id,
            rule_code=rule_code,
            rule_name=f"{rule_code}-{index}",
            formula="",
            status=status,
            left_value="100.00",
            right_value="99.00",
            diff_value="1.00",
            message="勾稽差异",
        ))
    db.commit()
    return run


def _seed_field_values(
    db, report, extract_run, *, address="ADDR-1", count=20, raw_value="100.00",
) -> None:
    for _ in range(count):
        db.add(UFAFieldValue(
            run_id=extract_run.id,
            report_id=report.id,
            category="净值",
            ufa_address=address,
            label="期末净值",
            raw_value=raw_value,
            numeric_value=100.0,
            source_table_index=1,
            source_row=1,
            source_col=1,
        ))
    db.commit()


def test_evidence_pack_requires_issue_or_rule_code(api_key_client, evidence_report):
    empty = _post_evidence(api_key_client, {"report_id": str(evidence_report.id)})
    assert empty.status_code == 422
    assert empty.json()["code"] == "INVALID_REQUEST"

    invalid_uuid = _post_evidence(api_key_client, {
        "report_id": str(evidence_report.id), "issue_id": "not-a-uuid",
    })
    assert invalid_uuid.status_code == 422
    assert invalid_uuid.json()["code"] == "INVALID_REQUEST"

    missing_rule = _post_evidence(api_key_client, {
        "report_id": str(evidence_report.id), "rule_code": "G-999",
    })
    assert missing_rule.status_code == 404
    assert missing_rule.json()["code"] == "EVIDENCE_NOT_FOUND"


def test_evidence_pack_rejects_cross_report_issue(api_key_client, db, evidence_report):
    other_report = seed_report(db, evidence_report.fund)
    issue = seed_issue(db, other_report, issue_source="rule", title="G-001 跨报告问题")

    response = _post_evidence(api_key_client, {
        "report_id": str(evidence_report.id), "issue_id": str(issue.id),
    })

    assert response.status_code == 404
    assert response.json()["code"] == "EVIDENCE_NOT_FOUND"


def test_evidence_pack_forbidden_fund_precedes_request_validation(
    db, api_key_client, evidence_report,
):
    seed_fund(db, code="040011")
    api_key_client.user.role = "fund_accountant"
    api_key_client.user.allowed_fund_codes = ["040011"]
    db.commit()

    # 连 issue_id/rule_code 同空的 422 都必须让位于报告级 403
    response = _post_evidence(api_key_client, {"report_id": str(evidence_report.id)})

    assert response.status_code == 403
    assert response.json()["code"] == "FORBIDDEN_FUND"


def test_evidence_pack_caps_and_trims_unbounded_snapshot(
    api_key_client, db, evidence_report,
):
    extract_run = _seed_extract_run(db, evidence_report)
    _seed_recon_results(db, evidence_report, extract_run, rule_code="G-001", count=12)
    _seed_field_values(db, evidence_report, extract_run, count=25)
    rule = UnifiedRule(
        rule_kind="reconciliation", code="G-001", name="勾稽规则", description="测试",
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)
    version = RuleVersion(
        rule_id=rule.id, version_no=1, snapshot={"padding": "x" * 30_000},
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    issue = seed_issue(
        db, evidence_report, issue_source="rule",
        title="G-001 ADDR-1 勾稽差异",
        unified_rule_id=rule.id, rule_version_id=version.id,
    )

    response = _post_evidence(api_key_client, {
        "report_id": str(evidence_report.id), "issue_id": str(issue.id),
    })

    assert response.status_code == 200
    result = response.json()["result"]
    assert len(result["recon_results"]) == 10
    assert result["recon_truncated"] is True
    assert len(result["field_values"]) == 20
    assert result["rule_version_snapshot"] is None
    assert result["truncated"] is True
    assert integration_response_size(result) <= 24_576
    assert len(response.content) <= 24_576


def test_evidence_pack_shrinks_field_values_to_budget(
    api_key_client, db, evidence_report,
):
    extract_run = _seed_extract_run(db, evidence_report)
    _seed_field_values(
        db, evidence_report, extract_run, count=20, raw_value="9" * 3000,
    )
    issue = seed_issue(db, evidence_report, issue_source="rule", title="ADDR-1 底稿值异常")

    response = _post_evidence(api_key_client, {
        "report_id": str(evidence_report.id), "issue_id": str(issue.id),
    })

    assert response.status_code == 200
    result = response.json()["result"]
    assert 0 < len(result["field_values"]) < 20
    assert result["truncated"] is True
    assert len(response.content) <= 24_576


def test_evidence_pack_rule_code_path(api_key_client, db, evidence_report):
    extract_run = _seed_extract_run(db, evidence_report)
    _seed_recon_results(db, evidence_report, extract_run, rule_code="G-777", count=2)

    response = _post_evidence(api_key_client, {
        "report_id": str(evidence_report.id), "rule_code": "G-777",
    })

    assert response.status_code == 200
    result = response.json()["result"]
    assert result["issue"]["issue_source"] == "ufa_reconciliation"
    assert [row["rule_code"] for row in result["recon_results"]] == ["G-777", "G-777"]
    assert result["truncated"] is False
    assert integration_response_size(result) <= 24_576


# ---------------------------------------------------------------------------
# 端点 #12：每日简报
# ---------------------------------------------------------------------------


def _pin_scanner_off(monkeypatch) -> None:
    from app.services import scanner as scanner_module

    monkeypatch.setattr(settings, "SCAN_WATCH_DIR", "")
    monkeypatch.setattr(scanner_module, "_scanner", None)
    monkeypatch.setattr(scanner_module, "_scan_task", None)


def test_daily_brief_scopes_quality_and_top_risks(db, monkeypatch):
    _pin_scanner_off(monkeypatch)

    fund_a = seed_fund(db, code="040020")
    fund_b = seed_fund(db, code="040021")
    report_a = seed_report(db, fund_a, status="待复核")
    report_b = seed_report(db, fund_b)
    operator = seed_user(db, username="brief-operator", role="reviewer")

    seed_issue(db, report_a, severity="danger", status="待处理", title="A 高危 1")
    seed_issue(db, report_a, severity="danger", status="待处理", title="A 高危 2")
    seed_issue(db, report_a, severity="danger", status="已确认", title="A 已确认")
    seed_issue(db, report_a, severity="warning", status="待处理", title="A 警告")
    seed_issue(db, report_b, severity="danger", status="待处理", title="B 高危")

    window_issue_a = seed_issue(db, report_a, severity="danger", status="待处理", title="窗口 A")
    window_issue_a.created_at = datetime(2026, 7, 21, 9, 0)
    window_issue_b = seed_issue(db, report_b, severity="danger", status="待处理", title="窗口 B")
    window_issue_b.created_at = datetime(2026, 7, 21, 9, 0)
    seed_audit_session(db, report_a, operator=operator, completed_at=datetime(2026, 7, 21, 10, 0))
    seed_audit_session(db, report_b, operator=operator, completed_at=datetime(2026, 7, 21, 10, 0))
    db.commit()

    user = seed_user(
        db, username="brief-auditor", role="auditor", allowed_fund_codes=["040020"],
    )
    brief = integration_service.get_daily_brief(db, user, now=datetime(2026, 7, 22, 10, 0))

    window = brief["disclosure_window"]
    assert window["in_window"] is True
    assert window["progress_pct"] == 27
    assert window["window_start"] == "2026-07-01"
    assert window["window_end"] == "2026-09-22"
    assert window["workdays_total"] == 60
    assert window["workdays_elapsed"] == 16

    quality = brief["recent_audit_quality"]
    assert quality["window"]["workdays"] == ["2026-07-20", "2026-07-21", "2026-07-22"]
    assert quality["reports_audited"] == 1  # 仅白名单内基金 A 的会话
    assert quality["issues"]["total"] == 1  # 仅基金 A 的窗口内问题
    assert quality["issues"]["danger"] == 1

    top = brief["high_risk_pending"]
    assert len(top) == 1
    assert top[0]["report_id"] == str(report_a.id)
    assert top[0]["fund_code"] == "040020"
    assert top[0]["danger_pending_count"] == 3
    assert top[0]["status"] == "待复核"
    assert top[0]["workbench_url"].endswith(f"/audit/{report_a.id}")
    assert brief["scanner"] == {"configured": False, "running": False}
    assert brief["truncated"] is False


def test_daily_brief_http_envelope(api_key_client):
    response = api_key_client.get(BRIEF)

    assert response.status_code == 200
    result = response.json()["result"]
    assert set(result) == {
        "generated_at", "disclosure_window", "recent_audit_quality",
        "high_risk_pending", "scanner", "truncated",
    }
    assert integration_response_size(result) <= 24_576
    assert len(response.content) <= 24_576


def test_daily_brief_trims_top_list_not_core_fields(db, monkeypatch):
    _pin_scanner_off(monkeypatch)
    fund = seed_fund(db, code="040030")
    for index in range(5):
        report = seed_report(db, fund)
        seed_issue(db, report, severity="danger", status="待处理", title=f"高危 {index}")
    monkeypatch.setattr(integration_service, "MAX_PAYLOAD_BYTES", 1200)

    brief = integration_service.get_daily_brief(
        db,
        seed_user(db, username="brief-admin", role="admin"),
        now=datetime(2026, 7, 22, 10, 0),
    )

    assert brief["truncated"] is True
    assert len(brief["high_risk_pending"]) < 5
    # 超限只缩 Top 列表，核心状态字段必须保留
    assert brief["disclosure_window"]["progress_pct"] == 27
    assert brief["recent_audit_quality"]["window"]["workdays"]
    assert brief["scanner"] == {"configured": False, "running": False}


@pytest.mark.parametrize("field", ["rule_description", "rule_engine_ref", "section_title"])
def test_evidence_pack_bounds_unbounded_rule_and_section_text(
    api_key_client, db, evidence_report, field,
):
    rule = UnifiedRule(
        rule_kind="reconciliation",
        code="G-888",
        name="规则名",
        description="说" * 10_000 if field == "rule_description" else "正常描述",
        engine_ref=("ref_" * 8_000) if field == "rule_engine_ref" else "engine:ok",
    )
    db.add(rule)
    db.commit()
    db.refresh(rule)

    issue = seed_issue(
        db,
        evidence_report,
        issue_source="rule",
        title="G-888 超长证据字段",
        unified_rule_id=rule.id,
    )
    issue.section_title = ("章" * 10_000) if field == "section_title" else "基金概况"
    db.commit()
    db.refresh(issue)

    http_resp = _post_evidence(api_key_client, {
        "report_id": str(evidence_report.id),
        "issue_id": str(issue.id),
    })
    assert http_resp.status_code == 200
    result = http_resp.json()["result"]
    assert result["truncated"] is True
    assert integration_response_size(result) <= 24_576
    assert len(http_resp.content) <= 24_576

    mcp_resp = api_key_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 91,
            "method": "tools/call",
            "params": {
                "name": "get_evidence_pack",
                "arguments": {
                    "report_id": str(evidence_report.id),
                    "issue_id": str(issue.id),
                },
            },
        },
    )
    assert mcp_resp.status_code == 200
    body = mcp_resp.json()["result"]
    assert body.get("isError") is not True
    assert len(body["content"][0]["text"].encode("utf-8")) <= 24_576
