"""recon_audit_detail 权威源镜像同步测试。"""
import pytest

from app.models.models import ReconAuditDetail
from app.services.ufa.recon_rule_sync import (
    is_mirrored_sheet,
    sync_add,
    sync_delete,
    sync_update,
)

SHEET = "跨期勾稽"


def _detail(db, rule_no):
    return db.query(ReconAuditDetail).filter_by(rule_sheet=SHEET, rule_no=rule_no).first()


class TestSyncAdd:
    def test_add_creates_mirror(self, db):
        warnings = sync_add(
            db,
            SHEET,
            rule_no="S-1",
            formula="[A] = [B]",
            meta={"applicable_report_types": ["年报"]},
        )
        assert warnings == []
        m = _detail(db, "S-1")
        assert m is not None
        assert m.standardized_formula == "[A] = [B]"
        assert m.raw_formula == "[A] = [B]"
        assert m.applicable_report_types == ["年报"]

    def test_add_empty_rule_no_raises(self, db):
        with pytest.raises(ValueError, match="序号为空"):
            sync_add(db, SHEET, rule_no="  ", formula="[A] = [B]", meta={})

    def test_add_duplicate_rule_no_raises(self, db):
        sync_add(db, SHEET, rule_no="S-2", formula="[A] = [B]", meta={})
        with pytest.raises(ValueError, match="已存在"):
            sync_add(db, SHEET, rule_no="S-2", formula="[C] = [D]", meta={})


class TestSyncUpdate:
    def test_update_rewrites_formula(self, db):
        sync_add(db, SHEET, rule_no="U-1", formula="[A] = [B]", meta={})
        warnings = sync_update(
            db,
            SHEET,
            old_rule_no="U-1",
            new_rule_no="U-1",
            formula="[C] = [D]",
            meta={},
        )
        assert warnings == []
        m = _detail(db, "U-1")
        assert m.standardized_formula == "[C] = [D]"
        assert m.raw_formula == "[C] = [D]"

    def test_update_rename_rule_no(self, db):
        sync_add(db, SHEET, rule_no="U-2", formula="[A] = [B]", meta={})
        sync_update(
            db,
            SHEET,
            old_rule_no="U-2",
            new_rule_no="U-9",
            formula="[A] = [B]",
            meta={},
        )
        assert _detail(db, "U-2") is None
        assert _detail(db, "U-9") is not None

    def test_update_rename_to_existing_raises(self, db):
        sync_add(db, SHEET, rule_no="U-3", formula="[A] = [B]", meta={})
        sync_add(db, SHEET, rule_no="U-4", formula="[C] = [D]", meta={})
        with pytest.raises(ValueError, match="已存在"):
            sync_update(
                db,
                SHEET,
                old_rule_no="U-3",
                new_rule_no="U-4",
                formula="[A] = [B]",
                meta={},
            )

    def test_update_missing_mirror_upserts_with_warning(self, db):
        warnings = sync_update(
            db,
            SHEET,
            old_rule_no="U-5",
            new_rule_no="U-5",
            formula="[A] = [B]",
            meta={},
        )
        assert any("补建" in w for w in warnings)
        assert _detail(db, "U-5") is not None

    def test_update_transformed_rule_warns_overwrite(self, db):
        # 模拟 610-613：standardized 有 ROUND 包装，raw 为原文
        db.add(
            ReconAuditDetail(
                rule_sheet=SHEET,
                rule_no="U-6",
                standardized_formula="ROUND([A] / [B] - 1, 4) = [C]",
                raw_formula="[A] / [B] - 1 = [C]",
            )
        )
        db.flush()
        warnings = sync_update(
            db,
            SHEET,
            old_rule_no="U-6",
            new_rule_no="U-6",
            formula="[X] = [Y]",
            meta={},
        )
        assert any("标准化变换" in w for w in warnings)
        assert _detail(db, "U-6").standardized_formula == "[X] = [Y]"


class TestSyncDelete:
    def test_delete_removes_mirror(self, db):
        sync_add(db, SHEET, rule_no="D-1", formula="[A] = [B]", meta={})
        sync_delete(db, SHEET, rule_no="D-1")
        assert _detail(db, "D-1") is None

    def test_delete_missing_mirror_is_noop(self, db):
        assert sync_delete(db, SHEET, rule_no="D-404") == []


def test_is_mirrored_sheet():
    assert is_mirrored_sheet("当期勾稽")
    assert is_mirrored_sheet("跨期勾稽")
    assert not is_mirrored_sheet("审计报告勾稽")
    assert not is_mirrored_sheet("账务数据勾稽")
