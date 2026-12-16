"""Phase 1b Task 4：章节目录/正文（端点 #7）与问题查询（端点 #8）契约测试。"""
from datetime import datetime
import pytest
from app.models.models import AuditIssue
from tests.conftest import seed_fund, seed_issue, seed_report
from app.core.config import settings
from app.services.integration_service import integration_response_size


@pytest.fixture
def report_with_sections(db, monkeypatch):
    monkeypatch.setattr(settings, "INTEGRATION_WEB_BASE_URL", "https://fund.internal")
    report = seed_report(db, seed_fund(db), report_type="年报")
    table_text = "\n".join([
        "| 项目 | 金额 |",
        "| --- | --- |",
        "| 净值 | 1000000 |",
        "| 资产 | 2000000 |",
        "| 负债 | 500000 |",
        "附注说明。",
    ])
    report.parsed_structure = {"sections": [
        {
            "id": "sec_1", "title": "管理人报告", "level": 1,
            "full_text": "本基金力争稳健收益。" * 6000,
            "paragraphs": [{"id": "p0", "text": "本基金力争稳健收益。" * 6000, "source_lines": [0], "page_number": 1, "start_offset": 0, "end_offset": 60000}],
        },
        {
            "id": "sec_2", "title": "财务报表附注", "level": 1,
            "full_text": table_text,
            "paragraphs": [{"id": "p1", "text": "附注说明。", "source_lines": [1], "page_number": 1, "start_offset": 0, "end_offset": 5}],
        },
    ]}
    seed_issue(db, report, issue_source="huaanwork_typo", title="稳健收溢", description="错别字")
    db.commit()
    return report


def test_sections_content_respects_utf8_budget_and_issue_urls(api_key_client, report_with_sections):
    toc = api_key_client.get(
        f"/api/v1/integration/reports/{report_with_sections.id}/sections?mode=toc"
    ).json()["result"]
    assert toc["items"][0]["content_hint"] == "text"
    assert toc["items"][1]["content_hint"] == "table_heavy"
    assert set(toc["items"][0]) == {"section_id", "title", "level", "char_count", "content_hint"}

    content = api_key_client.get(
        f"/api/v1/integration/reports/{report_with_sections.id}/sections?mode=content&section_ids=sec_1&offset=0"
    ).json()["result"]
    assert content["items"][0]["section_id"] == "sec_1"
    assert content["next_offset"] > 0
    assert integration_response_size(content) <= 24_576

    issues = api_key_client.get(
        f"/api/v1/integration/reports/{report_with_sections.id}/issues?issue_source=huaanwork_typo"
    ).json()["result"]
    assert issues["items"][0]["workbench_issue_url"].endswith("?issueId=" + issues["items"][0]["issue_id"])


def test_all_report_reads_forbidden_after_scope_shrink(
    db, api_key_client, report_with_sections,
):
    api_key_client.user.role = "fund_accountant"
    api_key_client.user.allowed_fund_codes = [report_with_sections.fund.code]
    db.commit()
    base = f"/api/v1/integration/reports/{report_with_sections.id}"
    assert api_key_client.get(f"{base}/sections?mode=content&section_ids=sec_1").status_code == 200

    api_key_client.user.allowed_fund_codes = []
    db.commit()
    for path in (
        f"{base}/sections?mode=toc",
        f"{base}/sections?mode=content&section_ids=sec_1",
        f"{base}/issues",
        f"{base}/ufa-summary",
    ):
        denied = api_key_client.get(path)
        assert denied.status_code == 403
        assert denied.json()["code"] == "FORBIDDEN_FUND"
        assert "full_text" not in denied.text


def test_issue_cursor_uses_created_at_and_id(db, api_key_client, report_with_sections):
    seed_issue(db, report_with_sections, issue_source="huaanwork_typo", title="第二处")
    rows = db.query(AuditIssue).filter_by(report_id=report_with_sections.id).all()
    for row in rows:
        row.created_at = datetime(2026, 12, 14, 8, 0, 0)
    db.commit()
    base = f"/api/v1/integration/reports/{report_with_sections.id}/issues?limit=1"
    page1 = api_key_client.get(base).json()["result"]
    page2 = api_key_client.get(f"{base}&cursor={page1['next_cursor']}").json()["result"]
    ids1 = {item["issue_id"] for item in page1["items"]}
    ids2 = {item["issue_id"] for item in page2["items"]}
    assert ids1.isdisjoint(ids2)
    assert ids1 | ids2 == {str(row.id) for row in rows}
    assert page2["next_cursor"] is None


def test_issue_workbench_url_is_null_when_base_empty_in_prod(
    api_key_client, report_with_sections, monkeypatch,
):
    monkeypatch.setattr(settings, "APP_DEBUG", False)
    monkeypatch.setattr(settings, "INTEGRATION_WEB_BASE_URL", "")
    issues = api_key_client.get(
        f"/api/v1/integration/reports/{report_with_sections.id}/issues?issue_source=huaanwork_typo"
    ).json()["result"]
    assert issues["items"][0]["workbench_issue_url"] is None


# ---------------------------------------------------------------------------
# 目录 content_hint 确定性阈值（Markdown 管道表统计）
# ---------------------------------------------------------------------------


def test_content_hint_threshold_boundaries():
    from app.services.integration_sections import section_content_hint

    pipe_60 = "|" + "a" * 58 + "|"  # 60 个非空字符
    # 管道表字符恰好占非空字符 60% → table_heavy
    assert section_content_hint({"full_text": pipe_60 + "\n" + "b" * 40}) == "table_heavy"
    # 略低于 60% 且不足 4 条管道行 → text（PDF 纯文本保守判 text）
    assert section_content_hint({"full_text": pipe_60 + "\n" + "b" * 41}) == "text"

    four_pipe_lines = "\n".join(["|" + "c" * 10 + "|"] * 4)
    # 4 条管道行恰好占非空行 50%（字符占比不足 60%）→ table_heavy
    assert section_content_hint(
        {"full_text": four_pipe_lines + "\n" + "\n".join(["d" * 40] * 4)}
    ) == "table_heavy"
    # 4 条管道行但占比不足一半 → text
    assert section_content_hint(
        {"full_text": four_pipe_lines + "\n" + "\n".join(["d" * 40] * 5)}
    ) == "text"

    # 显式段落 type 标记（外部/测试数据结构）→ table_heavy
    assert section_content_hint(
        {"full_text": "纯文字章节", "paragraphs": [{"type": "table", "text": "x"}]}
    ) == "table_heavy"
    # 无管道表的纯文本 → text
    assert section_content_hint(
        {"full_text": "第一段。\n第二段。", "paragraphs": [{"text": "第一段。"}]}
    ) == "text"
    # 空章节 → text
    assert section_content_hint({"full_text": ""}) == "text"


def test_content_hint_table_heavy_from_real_preprocess_docx(tmp_path):
    from docx import Document

    from app.services.docx_preprocessor import preprocess_docx
    from app.services.integration_sections import section_content_hint

    path = tmp_path / "report_with_table.docx"
    doc = Document()
    doc.add_paragraph("一、重要提示")
    doc.add_paragraph("基金管理人承诺以诚实信用、勤勉尽责的原则管理和运用基金资产。")
    table = doc.add_table(rows=4, cols=3)
    rows = [
        ["项目", "本年度", "上年度"],
        ["基金主代码", "040008", "040008"],
        ["本期利润", "1000000", "900000"],
        ["期末净值", "2000000", "1800000"],
    ]
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    doc.add_paragraph("附表说明。")
    doc.save(str(path))

    structured = preprocess_docx(str(path), report_id="r1")
    table_sections = [s for s in structured.sections if "|" in (s.full_text or "")]
    assert table_sections, "preprocess_docx 应把 DOCX 表格转成 Markdown 管道表追加到 full_text"
    assert section_content_hint(table_sections[0].model_dump()) == "table_heavy"
    # 同一文档内的纯文字章节必须是 text
    plain_sections = [s for s in structured.sections if "|" not in (s.full_text or "")]
    for section in plain_sections:
        assert section_content_hint(section.model_dump()) == "text"


# ---------------------------------------------------------------------------
# 正文切片：offset/next_offset 全量续读，字符（unicode_codepoint）坐标
# ---------------------------------------------------------------------------


def test_sections_content_offsets_continue_until_complete(api_key_client, report_with_sections):
    base = (
        f"/api/v1/integration/reports/{report_with_sections.id}"
        "/sections?mode=content&section_ids=sec_1"
    )
    full_text = report_with_sections.parsed_structure["sections"][0]["full_text"]
    collected: list[str] = []
    offset = 0
    for _ in range(64):
        page = api_key_client.get(f"{base}&offset={offset}").json()["result"]
        assert page["offset_encoding"] == "unicode_codepoint"
        assert integration_response_size(page) <= 24_576
        assert page["items"], "正文页不得为空（未到文末时）"
        for item in page["items"]:
            assert item["section_id"] == "sec_1"
            collected.append(item["text"])
        if page["next_offset"] is None:
            break
        assert page["next_offset"] > offset
        offset = page["next_offset"]
    else:
        raise AssertionError("正文分页未在 64 页内读完")
    assert "".join(collected) == full_text


def test_sections_content_multi_section_whitelist(db, api_key_client):
    report = seed_report(db, seed_fund(db, code="040099"), report_type="年报")
    report.parsed_structure = {"sections": [
        {"id": "a", "title": "甲", "level": 1, "full_text": "aaa"},
        {"id": "b", "title": "乙", "level": 2, "full_text": "bbb"},
        {"id": "c", "title": "丙", "level": 1, "full_text": "ccc"},
    ]}
    db.commit()
    result = api_key_client.get(
        f"/api/v1/integration/reports/{report.id}"
        "/sections?mode=content&section_ids=c,a&offset=0"
    ).json()["result"]
    # section_ids 是白名单（按报告章节顺序输出），全部内容小于预算时一次返回
    assert [item["section_id"] for item in result["items"]] == ["a", "c"]
    assert [item["text"] for item in result["items"]] == ["aaa", "ccc"]
    assert result["next_offset"] is None

    unknown = api_key_client.get(
        f"/api/v1/integration/reports/{report.id}"
        "/sections?mode=content&section_ids=not-exist&offset=0"
    ).json()["result"]
    assert unknown["items"] == []
    assert unknown["next_offset"] is None


# ---------------------------------------------------------------------------
# 问题 DTO / 过滤 / 422 游标
# ---------------------------------------------------------------------------

_ISSUE_DTO_KEYS = {
    "issue_id", "report_id", "section", "section_title", "title", "severity",
    "status", "issue_source", "element_type", "description", "ai_suggestion",
    "highlight_pos", "workbench_issue_url",
}


def test_issue_dto_contains_only_public_fields(api_key_client, report_with_sections):
    issues = api_key_client.get(
        f"/api/v1/integration/reports/{report_with_sections.id}/issues?issue_source=huaanwork_typo"
    ).json()["result"]
    assert set(issues["items"][0]) == _ISSUE_DTO_KEYS
    assert issues["items"][0]["report_id"] == str(report_with_sections.id)
    assert issues["items"][0]["section"] == "§1"
    assert issues["items"][0]["section_title"] == "测试章节"


def test_issue_filters_combine_with_report_scope(db, api_key_client, report_with_sections):
    danger = seed_issue(
        db, report_with_sections, severity="danger", status="已确认",
        title="高危已确认", issue_source="huaanwork_compliance",
    )
    danger.section = "§2"
    db.commit()
    filtered = api_key_client.get(
        f"/api/v1/integration/reports/{report_with_sections.id}/issues",
        params={"severity": "danger", "status": "已确认", "section": "§2",
                "issue_source": "huaanwork_compliance"},
    ).json()["result"]
    assert [item["issue_id"] for item in filtered["items"]] == [str(danger.id)]
    assert filtered["total"] == 1


def test_invalid_issue_cursor_returns_422(api_key_client, report_with_sections):
    response = api_key_client.get(
        f"/api/v1/integration/reports/{report_with_sections.id}/issues?cursor=not-a-cursor"
    )
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_CURSOR"


def test_sections_unknown_mode_rejected(api_key_client, report_with_sections):
    response = api_key_client.get(
        f"/api/v1/integration/reports/{report_with_sections.id}/sections?mode=bogus"
    )
    assert response.status_code == 422
    assert response.json()["code"] == "INVALID_REQUEST"


# ---------------------------------------------------------------------------
# BE-2（P1B-I3）：写入侧 24 KiB 单条包络守卫 + 读取侧显式 RESPONSE_TOO_LARGE
# ---------------------------------------------------------------------------


def test_external_issue_write_rejects_single_item_exceeding_24kib_and_keeps_issues_readable(
    db, api_key_client, monkeypatch,
):
    """合法长度上限的多字节中文外部问题序列化 >24,576 B：HTTP #11 与 MCP 写入均应进 rejected[]，
    同批合法兄弟条目照常入库，随后 #8 limit=1 返 200 且包络 ≤24,576。"""
    fake_redis = type("FakeRedis", (), {
        "set": lambda *args, **kwargs: "OK",
        "eval": lambda *args, **kwargs: 1,
    })()
    monkeypatch.setattr("app.services.external_issue_writer.get_redis", lambda: fake_redis)

    big_quote = "汉" * 4000
    sibling_quote = "本基金力争稳健收益，过往业绩不预示未来。"
    report = api_key_client.db.query(
        __import__("app.models.models", fromlist=["Report"]).Report
    ).first()
    if report is None:
        report = seed_report(db, seed_fund(db, code="040101"), report_type="年报")
    report.parsed_structure = {"sections": [{
        "id": "sec_1",
        "title": "管理人报告",
        "level": 1,
        "full_text": f"{sibling_quote}\n{big_quote}",
    }]}
    db.commit()

    oversized_http = {
        "external_key": "oversized-http-1",
        "section_id": "sec_1",
        "severity": "danger",
        "title": "题" * 500,
        "quote": big_quote,
        "description": "描" * 9000,
        "suggestion": "建" * 4000,
    }
    valid_http = {
        "external_key": "valid-http-1",
        "section_id": "sec_1",
        "severity": "warning",
        "title": "合法兄弟条目",
        "quote": sibling_quote,
        "description": "正常长度问题描述",
    }

    resp = api_key_client.post(
        f"/api/v1/integration/reports/{report.id}/external-issues",
        json={
            "issue_source": "huaanwork_compliance",
            "sync_mode": "diff",
            "scanned_section_ids": ["sec_1"],
            "issues": [oversized_http, valid_http],
        },
    )
    assert resp.status_code == 200
    body = resp.json()["result"]
    assert body["created"] == 1
    assert len(body["rejected"]) == 1
    assert body["rejected"][0]["external_key"] == "oversized-http-1"
    assert body["rejected"][0]["reason"] == "payload_too_large"
    assert db.query(AuditIssue).filter_by(report_id=report.id).count() == 1

    # 同等超限仅靠 quote（4,000 中文字符）经 MCP 路径也必须被拒绝
    oversized_mcp = {
        "external_key": "oversized-mcp-quote-only",
        "section_id": "sec_1",
        "severity": "warning",
        "title": "纯引用超限",
        "quote": big_quote,
        "description": "",
    }
    mcp_resp = api_key_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 11,
            "method": "tools/call",
            "params": {
                "name": "write_external_issues",
                "arguments": {
                    "report_id": str(report.id),
                    "issue_source": "huaanwork_compliance",
                    "sync_mode": "diff",
                    "scanned_section_ids": ["sec_1"],
                    "issues": [oversized_mcp],
                },
            },
        },
    )
    assert mcp_resp.status_code == 200
    mcp_result = __import__("json").loads(mcp_resp.json()["result"]["content"][0]["text"])
    assert mcp_result["created"] == 0
    assert mcp_result["rejected"][0]["reason"] == "payload_too_large"
    assert db.query(AuditIssue).filter_by(report_id=report.id).count() == 1

    # #8 limit=1 HTTP 与 MCP 均稳定 200 且 ≤ 24,576 B
    http_issues = api_key_client.get(
        f"/api/v1/integration/reports/{report.id}/issues?limit=1"
    )
    assert http_issues.status_code == 200
    assert len(http_issues.content) <= 24_576
    assert [i["title"] for i in http_issues.json()["result"]["items"]] == ["合法兄弟条目"]

    mcp_issues = api_key_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 12,
            "method": "tools/call",
            "params": {
                "name": "query_audit_issues",
                "arguments": {"report_id": str(report.id), "limit": 1},
            },
        },
    )
    assert mcp_issues.status_code == 200
    assert mcp_issues.json()["result"].get("isError") is not True


def test_preexisting_oversized_issue_returns_explicit_response_too_large_not_internal_error(
    db, api_key_client,
):
    """既有历史超限行在 #8 读取时应返回结构化 RESPONSE_TOO_LARGE（而非通用 INTERNAL_ERROR）。"""
    report = seed_report(db, seed_fund(db, code="040102"), report_type="年报")
    seed_issue(
        db,
        report,
        issue_source="huaanwork_compliance",
        title="历史毒丸问题",
        description="毒" * 9000,
    )
    http_resp = api_key_client.get(
        f"/api/v1/integration/reports/{report.id}/issues?limit=1"
    )
    assert http_resp.status_code == 500
    assert http_resp.json()["code"] == "RESPONSE_TOO_LARGE"

    mcp_resp = api_key_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 13,
            "method": "tools/call",
            "params": {
                "name": "query_audit_issues",
                "arguments": {"report_id": str(report.id), "limit": 1},
            },
        },
    )
    assert mcp_resp.status_code == 200
    assert mcp_resp.json()["result"]["isError"] is True
    assert __import__("json").loads(mcp_resp.json()["result"]["content"][0]["text"])["code"] == "RESPONSE_TOO_LARGE"


def test_sections_oversized_single_item_maps_to_response_too_large(
    api_key_client, report_with_sections, monkeypatch
):
    from app.services import integration_sections

    monkeypatch.setattr(
        integration_sections,
        "build_sections_toc",
        lambda _secs: (_ for _ in ()).throw(ValueError("single integration response exceeds 24576 bytes")),
    )
    resp = api_key_client.get(f"/api/v1/integration/reports/{report_with_sections.id}/sections?mode=toc")
    assert resp.status_code == 500
    assert resp.json()["code"] == "RESPONSE_TOO_LARGE"

    mcp_resp = api_key_client.post(
        "/mcp",
        json={
            "jsonrpc": "2.0",
            "id": 14,
            "method": "tools/call",
            "params": {
                "name": "get_sections_toc",
                "arguments": {"report_id": str(report_with_sections.id)},
            },
        },
    )
    assert mcp_resp.status_code == 200
    assert mcp_resp.json()["result"]["isError"] is True
    assert __import__("json").loads(mcp_resp.json()["result"]["content"][0]["text"])["code"] == "RESPONSE_TOO_LARGE"
