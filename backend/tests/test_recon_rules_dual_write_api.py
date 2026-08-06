"""钩稽规则端点双写测试：当期/跨期 CRUD 同步 recon_audit_detail。"""
from unittest.mock import patch

import pytest

from app.models.models import ReconAuditDetail, ReconCrossRule, ReconCurrentRule


@pytest.fixture(autouse=True)
def _no_reload():
    """热重载在测试环境无意义且会连真实 DB，统一 mock。"""
    with patch(
        "app.services.ufa.rules_manager.UFARulesManager.reload",
        return_value={"success": True},
    ):
        yield


def _details(db, sheet):
    return db.query(ReconAuditDetail).filter_by(rule_sheet=sheet).all()


class TestAdd:
    def test_add_cross_rule_mirrors_to_audit_detail(self, client, db):
        resp = client.post(
            "/api/recon-rules/rows?sheet=跨期勾稽",
            json={
                "data": {
                    "序号": "API-1",
                    "勾稽公式": "[A] = [B]",
                    "适用报告类型": "年报",
                },
            },
        )
        assert resp.status_code == 200, resp.text
        assert db.query(ReconCrossRule).filter_by(rule_no="API-1").count() == 1
        mirrors = _details(db, "跨期勾稽")
        assert len(mirrors) == 1
        assert mirrors[0].rule_no == "API-1"
        assert mirrors[0].standardized_formula == "[A] = [B]"
        assert mirrors[0].applicable_report_types == ["年报"]

    def test_add_duplicate_rule_no_rolls_back_both(self, client, db):
        db.add(
            ReconAuditDetail(
                rule_sheet="跨期勾稽",
                rule_no="API-2",
                standardized_formula="[X] = [Y]",
                raw_formula="[X] = [Y]",
            )
        )
        db.commit()
        resp = client.post(
            "/api/recon-rules/rows?sheet=跨期勾稽",
            json={"data": {"序号": "API-2", "勾稽公式": "[A] = [B]"}},
        )
        assert resp.status_code == 400
        # 独立表也不应落库（整体回滚）
        assert db.query(ReconCrossRule).filter_by(rule_no="API-2").count() == 0

    def test_add_non_mirrored_sheet_unchanged(self, client, db):
        resp = client.post(
            "/api/recon-rules/rows?sheet=账务数据勾稽",
            json={"data": {"序号": "API-3", "勾稽公式": "[A] = [B]"}},
        )
        assert resp.status_code == 200, resp.text
        assert _details(db, "账务数据勾稽") == []


class TestUpdate:
    def _seed(self, db):
        rule = ReconCrossRule(rule_no="API-4", formula="[A] = [B]")
        db.add(rule)
        db.add(
            ReconAuditDetail(
                rule_sheet="跨期勾稽",
                rule_no="API-4",
                standardized_formula="[A] = [B]",
                raw_formula="[A] = [B]",
                problem_type="数值勾稽",
                severity="major",
            )
        )
        db.commit()
        return rule

    def test_update_mirrors_formula_and_keeps_detail_only_fields(self, client, db):
        rule = self._seed(db)
        resp = client.put(
            f"/api/recon-rules/rows/{rule.id}?sheet=跨期勾稽",
            json={"data": {"序号": "API-4", "勾稽公式": "[C] = [D]"}},
        )
        assert resp.status_code == 200, resp.text
        m = (
            db.query(ReconAuditDetail)
            .filter_by(rule_sheet="跨期勾稽", rule_no="API-4")
            .one()
        )
        assert m.standardized_formula == "[C] = [D]"
        assert m.raw_formula == "[C] = [D]"
        # audit_detail 独有字段保留
        assert m.problem_type == "数值勾稽"
        assert m.severity == "major"

    def test_update_rename_rule_no_moves_mirror(self, client, db):
        rule = self._seed(db)
        resp = client.put(
            f"/api/recon-rules/rows/{rule.id}?sheet=跨期勾稽",
            json={"data": {"序号": "API-4R", "勾稽公式": "[A] = [B]"}},
        )
        assert resp.status_code == 200, resp.text
        assert (
            db.query(ReconAuditDetail)
            .filter_by(rule_sheet="跨期勾稽", rule_no="API-4")
            .count()
            == 0
        )
        assert (
            db.query(ReconAuditDetail)
            .filter_by(rule_sheet="跨期勾稽", rule_no="API-4R")
            .count()
            == 1
        )

    def test_update_transformed_rule_returns_warning(self, client, db):
        rule = ReconCrossRule(rule_no="API-5", formula="[A] / [B] - 1 = [C]")
        db.add(rule)
        db.add(
            ReconAuditDetail(
                rule_sheet="跨期勾稽",
                rule_no="API-5",
                standardized_formula="ROUND([A] / [B] - 1, 4) = [C]",
                raw_formula="[A] / [B] - 1 = [C]",
            )
        )
        db.commit()
        resp = client.put(
            f"/api/recon-rules/rows/{rule.id}?sheet=跨期勾稽",
            json={"data": {"序号": "API-5", "勾稽公式": "[X] = [Y]"}},
        )
        assert resp.status_code == 200, resp.text
        assert any("标准化变换" in w for w in resp.json().get("sync_warnings", []))


class TestDelete:
    def test_delete_removes_both_tables(self, client, db):
        rule = ReconCrossRule(rule_no="API-6", formula="[A] = [B]")
        db.add(rule)
        db.add(
            ReconAuditDetail(
                rule_sheet="跨期勾稽",
                rule_no="API-6",
                standardized_formula="[A] = [B]",
                raw_formula="[A] = [B]",
            )
        )
        db.commit()
        resp = client.delete(f"/api/recon-rules/rows/{rule.id}?sheet=跨期勾稽")
        assert resp.status_code == 200, resp.text
        assert db.query(ReconCrossRule).filter_by(rule_no="API-6").count() == 0
        assert (
            db.query(ReconAuditDetail)
            .filter_by(rule_sheet="跨期勾稽", rule_no="API-6")
            .count()
            == 0
        )

    def test_delete_without_mirror_still_succeeds(self, client, db):
        rule = ReconCurrentRule(rule_no="API-7", formula="[A] = [B]")
        db.add(rule)
        db.commit()
        resp = client.delete(f"/api/recon-rules/rows/{rule.id}?sheet=当期勾稽")
        assert resp.status_code == 200, resp.text
        assert db.query(ReconCurrentRule).filter_by(rule_no="API-7").count() == 0


class TestImport:
    def _xlsx(self, rows: list[list[str]]) -> bytes:
        import io

        import openpyxl

        wb = openpyxl.Workbook()
        ws = wb.active
        ws.append(["序号", "勾稽公式", "排除新基金", "不适用跨期", "备注"])
        for r in rows:
            ws.append(r)
        buf = io.BytesIO()
        wb.save(buf)
        wb.close()
        return buf.getvalue()

    def test_import_mirrors_all_rows(self, client, db):
        content = self._xlsx(
            [
                ["IMP-1", "[A] = [B]", "", "", ""],
                ["IMP-2", "[C] = [D]", "", "", ""],
            ]
        )
        resp = client.post(
            "/api/recon-rules/import?sheet=跨期勾稽",
            files={
                "file": (
                    "rules.xlsx",
                    content,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
        assert resp.status_code == 200, resp.text
        assert db.query(ReconCrossRule).count() == 2
        mirrors = _details(db, "跨期勾稽")
        assert {m.rule_no for m in mirrors} == {"IMP-1", "IMP-2"}

    def test_import_conflict_rolls_back_everything(self, client, db):
        db.add(
            ReconAuditDetail(
                rule_sheet="跨期勾稽",
                rule_no="IMP-3",
                standardized_formula="[X] = [Y]",
                raw_formula="[X] = [Y]",
            )
        )
        db.commit()
        content = self._xlsx(
            [
                ["IMP-3", "[A] = [B]", "", "", ""],
                ["IMP-4", "[C] = [D]", "", "", ""],
            ]
        )
        resp = client.post(
            "/api/recon-rules/import?sheet=跨期勾稽",
            files={
                "file": (
                    "rules.xlsx",
                    content,
                    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                )
            },
        )
        assert resp.status_code == 400
        # 整批回滚：IMP-4 也不应落库
        assert db.query(ReconCrossRule).count() == 0
