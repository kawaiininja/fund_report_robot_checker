"""账务数据提取规则表 CRUD / 导入导出 API 测试。"""

_SHEET = "账务数据提取规则"


def test_list_sheets(client):
    resp = client.get("/api/account-extraction-rules/sheets")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["filename"] == "账务数据提取规则表.xlsx"
    assert any(s["name"] == _SHEET for s in data["sheets"])


def test_crud_roundtrip(client):
    row = {
        "文件名关键词": "资产负债表;合并",
        "Sheet名关键词": "资产负债",
        "表格名": "资产负债表",
        "标题行数": "1",
        "项目列": "A",
        "数据起始列": "B",
        "列数": "X",
        "列名1": "期末数",
        "列名2": "期初数",
        "份额处理": "无",
        "基金代码来源": "文件名",
        "基金代码正则": r"(\d{6})",
        "对应年报表格": "3.1 资产负债表",
        "提取方式": "逐行",
    }
    resp = client.post("/api/account-extraction-rules/rows", params={"sheet": _SHEET}, json={"data": row})
    assert resp.status_code == 200, resp.text
    record_id = resp.json()["row"]["id"]

    resp = client.get("/api/account-extraction-rules", params={"sheet": _SHEET})
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["文件名关键词"] == "资产负债表;合并"
    assert items[0]["列名1"] == "期末数"
    assert items[0]["列名2"] == "期初数"

    resp = client.put(
        f"/api/account-extraction-rules/rows/{record_id}",
        params={"sheet": _SHEET},
        json={"data": {**row, "表格名": "资产负债表新"}},
    )
    assert resp.status_code == 200, resp.text
    assert "synced_formulas" in resp.json()

    resp = client.delete(f"/api/account-extraction-rules/rows/{record_id}", params={"sheet": _SHEET})
    assert resp.status_code == 200
    resp = client.get("/api/account-extraction-rules", params={"sheet": _SHEET})
    assert resp.json()["total"] == 0


def test_default_page_size_is_20(client):
    resp = client.get("/api/account-extraction-rules")
    assert resp.status_code == 200
    assert resp.json()["page_size"] == 20


def test_export_import_roundtrip(client):
    row = {"文件名关键词": "利润表", "表格名": "利润表", "列名1": "本期"}
    client.post("/api/account-extraction-rules/rows", params={"sheet": _SHEET}, json={"data": row})
    resp = client.get("/api/account-extraction-rules/export", params={"sheet": _SHEET})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/vnd.openxmlformats")

    resp = client.post(
        "/api/account-extraction-rules/import",
        params={"sheet": _SHEET},
        files={"file": ("账务数据提取规则表.xlsx", resp.content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert resp.status_code == 200, resp.text
    # 追加模式：原有 1 行 + 导入 1 行
    resp = client.get("/api/account-extraction-rules", params={"sheet": _SHEET})
    assert resp.json()["total"] == 2
