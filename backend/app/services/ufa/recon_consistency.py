"""当期/跨期勾稽双写一致性检查。

强断言：独立表与权威源 rule_no 集合相等（双向无孤儿 —— 555/557 事故形态）。
弱断言：standardized 与独立表 formula 的分叉不超出已知白名单（标准化变换规则）。
"""

from __future__ import annotations

from sqlalchemy.orm import Session

from app.models.models import (
    ReconAuditDetail,
    ReconCrossRule,
    ReconCurrentRule,
)

# 2026-08-06 实测存量分叉：标准化变换（ROUND 包装/份额扩展）的合法规则
KNOWN_DIVERGENCES = frozenset({
    ("跨期勾稽", "610"), ("跨期勾稽", "611"),
    ("跨期勾稽", "612"), ("跨期勾稽", "613"),
    ("当期勾稽", "G-一季报-7"), ("当期勾稽", "G-二季报-7"),
    ("当期勾稽", "G-三季报-7"), ("当期勾稽", "G-四季报-7"),
})

_SHEET_MODELS = {"当期勾稽": ReconCurrentRule, "跨期勾稽": ReconCrossRule}


def check_dual_write_consistency(db: Session) -> dict:
    report: dict = {}
    for sheet, model in _SHEET_MODELS.items():
        standalone = {
            r.rule_no: (r.formula or "").strip()
            for r in db.query(model).all()
        }
        detail = {
            r.rule_no: (r.standardized_formula or "").strip()
            for r in db.query(ReconAuditDetail)
            .filter(ReconAuditDetail.rule_sheet == sheet)
            .all()
        }
        only_standalone = sorted(set(standalone) - set(detail))
        only_detail = sorted(set(detail) - set(standalone))
        diverged = {
            no for no in set(standalone) & set(detail)
            if standalone[no] != detail[no]
        }
        new_divergences = sorted(
            no for no in diverged if (sheet, no) not in KNOWN_DIVERGENCES
        )
        report[sheet] = {
            "only_standalone": only_standalone,
            "only_detail": only_detail,
            "new_divergences": new_divergences,
        }
    return report


def has_violations(report: dict) -> bool:
    return any(
        section["only_standalone"]
        or section["only_detail"]
        or section["new_divergences"]
        for section in report.values()
    )
