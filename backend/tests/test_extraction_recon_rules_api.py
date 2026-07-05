"""表格提取规则 / 勾稽规则 Excel API 分页默认值回归测试"""

import pytest


@pytest.mark.parametrize(
    "path",
    ["/api/extraction-rules", "/api/recon-rules"],
)
def test_list_rules_default_page_size_is_20(client, path):
    resp = client.get(path)
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["page_size"] == 20
    assert len(data["items"]) <= 20


def test_list_fund_info_default_page_size_is_20(client):
    resp = client.get("/api/fund-info")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["page_size"] == 20
    assert len(data["items"]) <= 20


def test_list_extraction_rules_respects_page_size(client):
    resp = client.get("/api/extraction-rules", params={"page_size": 5})
    assert resp.status_code == 200
    data = resp.json()
    assert data["page_size"] == 5
    assert len(data["items"]) <= 5
