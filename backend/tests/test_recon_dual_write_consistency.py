"""双写一致性护栏：检测独立表与权威源漂移。"""
import pytest
from sqlalchemy.exc import IntegrityError

from app.models.models import ReconAuditDetail, ReconCrossRule
from app.services.ufa.recon_consistency import (
    KNOWN_DIVERGENCES,
    check_dual_write_consistency,
    has_violations,
)

SHEET = "跨期勾稽"


def test_clean_data_passes(db):
    db.add(ReconCrossRule(rule_no="C-1", formula="[A] = [B]"))
    db.add(
        ReconAuditDetail(
            rule_sheet=SHEET,
            rule_no="C-1",
            standardized_formula="[A] = [B]",
            raw_formula="[A] = [B]",
        )
    )
    db.commit()
    report = check_dual_write_consistency(db)
    assert not has_violations(report)


def test_orphan_in_detail_detected(db):
    # 555/557 事故形态：权威源有、独立表无
    db.add(
        ReconAuditDetail(
            rule_sheet=SHEET,
            rule_no="555",
            standardized_formula="[A] = [B]",
            raw_formula="[A] = [B]",
        )
    )
    db.commit()
    report = check_dual_write_consistency(db)
    assert "555" in report[SHEET]["only_detail"]
    assert has_violations(report)


def test_orphan_in_standalone_detected(db):
    db.add(ReconCrossRule(rule_no="C-2", formula="[A] = [B]"))
    db.commit()
    report = check_dual_write_consistency(db)
    assert "C-2" in report[SHEET]["only_standalone"]
    assert has_violations(report)


def test_known_divergence_whitelisted_new_ones_flagged(db):
    # 白名单内：standalone≈raw、standardized 有 ROUND —— 不得进入 new_divergences
    db.add(ReconCrossRule(rule_no="610", formula="[A] / [B] - 1 = [C]"))
    db.add(
        ReconAuditDetail(
            rule_sheet=SHEET,
            rule_no="610",
            standardized_formula="ROUND([A] / [B] - 1, 4) = [C]",
            raw_formula="[A] / [B] - 1 = [C]",
        )
    )
    # 白名单外新分叉：必须检出
    db.add(ReconCrossRule(rule_no="C-3", formula="[A] = [B]"))
    db.add(
        ReconAuditDetail(
            rule_sheet=SHEET,
            rule_no="C-3",
            standardized_formula="ROUND([A], 4) = [B]",
            raw_formula="[A] = [B]",
        )
    )
    db.commit()
    report = check_dual_write_consistency(db)
    assert "610" not in report[SHEET]["new_divergences"]
    assert "C-3" in report[SHEET]["new_divergences"]
    assert has_violations(report)
    assert (SHEET, "610") in KNOWN_DIVERGENCES


def test_unique_constraint_blocks_duplicate_detail(db):
    db.add(
        ReconAuditDetail(
            rule_sheet=SHEET,
            rule_no="UQ-1",
            standardized_formula="[A] = [B]",
            raw_formula="[A] = [B]",
        )
    )
    db.add(
        ReconAuditDetail(
            rule_sheet=SHEET,
            rule_no="UQ-1",
            standardized_formula="[C] = [D]",
            raw_formula="[C] = [D]",
        )
    )
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()
