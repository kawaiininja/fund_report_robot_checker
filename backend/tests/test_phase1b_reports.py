"""Phase 1b Task 3: 报告列表（端点 #5）与摘要（端点 #6）契约测试。"""

from datetime import date, datetime
from types import SimpleNamespace
import uuid
import pytest
from app.models.models import Report
from tests.conftest import seed_fund, seed_issue, seed_report
from app.core.config import settings


@pytest.fixture
def seeded_integration_reports(db, monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATION_WEB_BASE_URL", "https://fund.internal")
    fund = seed_fund(db, code="000001")
    report = seed_report(db, fund, report_type="年报")
    report.period_end = date(2026, 12, 31)
    seed_issue(db, report, issue_source="banned_word", severity="danger", title="禁用词：保本")
    seed_issue(db, report, issue_source="huaanwork_compliance", severity="warning", title="收益承诺表述")
    seed_issue(db, report, issue_source=None, severity="info", title="存量无来源问题")
    db.commit()
    return SimpleNamespace(report_id=str(report.id), fund_id=str(fund.id))


def test_report_list_filters_and_summary_groups_new_sources(api_key_client, seeded_integration_reports):
    response = api_key_client.get(
        "/api/v1/integration/reports?fund_code=000001&report_type=annual&period=2026&issue_level=danger"
    )
    assert response.status_code == 200
    result = response.json()["result"]
    assert result["total"] == 1
    assert result["items"][0]["fund_code"] == "000001"
    assert set(result["items"][0]) <= {
        "report_id", "fund_code", "report_type", "period_end", "status",
        "issue_counts", "created_at", "workbench_url",
    }

    summary = api_key_client.get(
        f"/api/v1/integration/reports/{seeded_integration_reports.report_id}/summary"
    ).json()["result"]
    assert summary["issues_by_source"]["banned_word"]["danger"] == 1
    assert summary["issues_by_source"]["huaanwork_compliance"]["warning"] == 1
    assert summary["issues_by_source"]["unknown"]["info"] == 1
    assert summary["workbench_url"].startswith("https://fund.internal/audit/")


def test_summary_forbidden_after_scope_shrink_but_list_is_empty(
    db, api_key_client, seeded_integration_reports,
):
    api_key_client.user.role = "fund_accountant"
    api_key_client.user.allowed_fund_codes = ["000001"]
    db.commit()
    allowed = api_key_client.get("/api/v1/integration/reports?fund_code=000001&limit=1")
    assert allowed.status_code == 200  # 已 JOIN 的白名单不得再 JOIN Fund。
    assert api_key_client.get(
        f"/api/v1/integration/reports/{seeded_integration_reports.report_id}/summary"
    ).status_code == 200

    api_key_client.user.allowed_fund_codes = []
    db.commit()
    listed = api_key_client.get("/api/v1/integration/reports?fund_code=000001")
    assert listed.status_code == 200
    assert listed.json()["result"]["items"] == []
    denied = api_key_client.get(
        f"/api/v1/integration/reports/{seeded_integration_reports.report_id}/summary"
    )
    assert denied.status_code == 403
    assert denied.json()["code"] == "FORBIDDEN_FUND"
    assert "full_text" not in denied.text


def test_same_second_composite_cursor_pages_without_overlap(
    db, api_key_client, seeded_integration_reports,
):
    first = db.get(Report, uuid.UUID(seeded_integration_reports.report_id))
    second = seed_report(db, first.fund, report_type="年报")
    same_time = datetime(2026, 12, 14, 8, 0, 0)
    first.created_at = same_time
    second.created_at = same_time
    db.commit()

    page1 = api_key_client.get("/api/v1/integration/reports?fund_code=000001&limit=1").json()["result"]
    page2 = api_key_client.get(
        f"/api/v1/integration/reports?fund_code=000001&limit=1&cursor={page1['next_cursor']}"
    ).json()["result"]
    ids1 = {item["report_id"] for item in page1["items"]}
    ids2 = {item["report_id"] for item in page2["items"]}
    assert ids1.isdisjoint(ids2)
    assert ids1 | ids2 == {str(first.id), str(second.id)}
    assert page2["next_cursor"] is None


@pytest.mark.parametrize("path_kind", ["list", "summary"])
def test_workbench_url_is_null_when_base_empty_in_prod(
    api_key_client, seeded_integration_reports, monkeypatch, path_kind,
):
    monkeypatch.setattr(settings, "APP_DEBUG", False)
    monkeypatch.setattr(settings, "INTEGRATION_WEB_BASE_URL", "")
    if path_kind == "list":
        items = api_key_client.get(
            "/api/v1/integration/reports?fund_code=000001"
        ).json()["result"]["items"]
        assert items[0]["workbench_url"] is None
    else:
        summary = api_key_client.get(
            f"/api/v1/integration/reports/{seeded_integration_reports.report_id}/summary"
        ).json()["result"]
        assert summary["workbench_url"] is None
