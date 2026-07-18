"""勾稽规则公式在线校验（G3）与保存后热重载（G4）测试"""

import uuid

import pytest

from app.services.rule_version_service import get_current_ruleset_revision


VALID_FORMULA = "账务_利润表_净利润 = 7.2 利润表_四、净利润（净亏损以“-”号填列）_本年度"
INVALID_FORMULA = "账务_利润表_净利润 7.2 利润表"
SEMANTIC_WARN_FORMULA = "某基金_净值增长率_过去三个月 = 某基准_收益率_过去一年"


def _revision(db) -> int:
    return get_current_ruleset_revision(db)


class TestValidateEndpoint:
    def test_valid_formula(self, client):
        resp = client.post("/api/recon-rules/validate", json={"formula": VALID_FORMULA})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["valid"] is True
        assert data["error"] is None

    def test_invalid_formula(self, client):
        resp = client.post("/api/recon-rules/validate", json={"formula": INVALID_FORMULA})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["valid"] is False
        assert data["error"]

    def test_semantic_warnings_returned_but_valid(self, client):
        resp = client.post("/api/recon-rules/validate", json={"formula": SEMANTIC_WARN_FORMULA})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["valid"] is True
        assert any(w["warning_type"] == "time_window_mismatch" for w in data["warnings"])

    def test_empty_formula_rejected(self, client):
        resp = client.post("/api/recon-rules/validate", json={"formula": "  "})
        assert resp.status_code == 200
        assert resp.json()["valid"] is False


class TestSaveTimeValidation:
    def test_add_row_rejects_unparsable_formula(self, client):
        resp = client.post(
            "/api/recon-rules/rows",
            params={"sheet": "当期勾稽"},
            json={"data": {"序号": "T001", "勾稽公式": INVALID_FORMULA}},
        )
        assert resp.status_code == 400, resp.text
        assert "公式" in resp.text

    def test_add_row_accepts_valid_formula(self, client):
        resp = client.post(
            "/api/recon-rules/rows",
            params={"sheet": "当期勾稽"},
            json={"data": {"序号": "T002", "勾稽公式": VALID_FORMULA}},
        )
        assert resp.status_code == 200, resp.text

    def test_update_row_rejects_unparsable_formula(self, client):
        add = client.post(
            "/api/recon-rules/rows",
            params={"sheet": "当期勾稽"},
            json={"data": {"序号": "T003", "勾稽公式": VALID_FORMULA}},
        )
        assert add.status_code == 200, add.text
        record_id = add.json()["id"]
        resp = client.put(
            f"/api/recon-rules/rows/{record_id}",
            params={"sheet": "当期勾稽"},
            json={"data": {"勾稽公式": INVALID_FORMULA}},
        )
        assert resp.status_code == 400, resp.text

    def test_add_row_semantic_warning_does_not_block(self, client):
        resp = client.post(
            "/api/recon-rules/rows",
            params={"sheet": "当期勾稽"},
            json={"data": {"序号": "T004", "勾稽公式": SEMANTIC_WARN_FORMULA}},
        )
        assert resp.status_code == 200, resp.text
        assert resp.json().get("warnings")


class TestHotReloadOnChange:
    def test_add_row_bumps_ruleset_revision(self, client, db):
        before = _revision(db)
        resp = client.post(
            "/api/recon-rules/rows",
            params={"sheet": "当期勾稽"},
            json={"data": {"序号": "T010", "勾稽公式": VALID_FORMULA}},
        )
        assert resp.status_code == 200, resp.text
        assert _revision(db) == before + 1

    def test_update_row_bumps_ruleset_revision(self, client, db):
        add = client.post(
            "/api/recon-rules/rows",
            params={"sheet": "当期勾稽"},
            json={"data": {"序号": "T011", "勾稽公式": VALID_FORMULA}},
        )
        record_id = add.json()["id"]
        before = _revision(db)
        resp = client.put(
            f"/api/recon-rules/rows/{record_id}",
            params={"sheet": "当期勾稽"},
            json={"data": {"备注": "修改"}},
        )
        assert resp.status_code == 200, resp.text
        assert _revision(db) == before + 1

    def test_delete_row_bumps_ruleset_revision(self, client, db):
        add = client.post(
            "/api/recon-rules/rows",
            params={"sheet": "当期勾稽"},
            json={"data": {"序号": "T012", "勾稽公式": VALID_FORMULA}},
        )
        record_id = add.json()["id"]
        before = _revision(db)
        resp = client.delete(
            f"/api/recon-rules/rows/{record_id}",
            params={"sheet": "当期勾稽"},
        )
        assert resp.status_code == 200, resp.text
        assert _revision(db) == before + 1

    def test_failed_add_does_not_bump_revision(self, client, db):
        before = _revision(db)
        resp = client.post(
            "/api/recon-rules/rows",
            params={"sheet": "当期勾稽"},
            json={"data": {"序号": "T013", "勾稽公式": INVALID_FORMULA}},
        )
        assert resp.status_code == 400
        assert _revision(db) == before


class TestHotReloadOtherRuleRouters:
    def test_extraction_rules_add_bumps_revision(self, client, db):
        before = _revision(db)
        resp = client.post(
            "/api/extraction-rules/rows",
            params={"sheet": "表格要素提取规则"},
            json={"data": {"报告类型": "年报", "表格名称": "测试表"}},
        )
        assert resp.status_code == 200, resp.text
        assert _revision(db) == before + 1

    def test_fund_info_add_bumps_revision(self, client, db):
        before = _revision(db)
        resp = client.post(
            "/api/fund-info/rows",
            params={"sheet": "基金类别信息"},
            json={"data": {"基金代码": "000001", "基金名称": "测试基金"}},
        )
        assert resp.status_code == 200, resp.text
        assert _revision(db) == before + 1
