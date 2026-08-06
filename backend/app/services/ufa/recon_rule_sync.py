"""当期/跨期勾稽规则 → recon_audit_detail 权威源镜像（双写）。

所有函数只 flush 不 commit —— 事务边界由调用方（钩稽路由）控制，
确保独立表与权威源要么一起提交，要么一起回滚。

设计文档：docs/superpowers/specs/2026-08-06-recon-dual-write-sync-design.md
"""

from __future__ import annotations

import logging

from sqlalchemy.orm import Session

from app.models.models import ReconAuditDetail

logger = logging.getLogger(__name__)

MIRRORED_SHEETS = ("当期勾稽", "跨期勾稽")
MIRROR_META_FIELDS = (
    "applicable_fund_types",
    "excluded_fund_types",
    "applicable_report_types",
)


def is_mirrored_sheet(sheet: str) -> bool:
    return sheet in MIRRORED_SHEETS


def meta_from_record(record) -> dict:
    """从独立表 ORM 记录提取可镜像的 JSONB 元数据。"""
    return {f: getattr(record, f, None) for f in MIRROR_META_FIELDS}


def _find_mirror(db: Session, sheet: str, rule_no: str) -> ReconAuditDetail | None:
    return (
        db.query(ReconAuditDetail)
        .filter(
            ReconAuditDetail.rule_sheet == sheet,
            ReconAuditDetail.rule_no == rule_no,
        )
        .first()
    )


def _apply_meta(mirror: ReconAuditDetail, meta: dict) -> None:
    for f in MIRROR_META_FIELDS:
        setattr(mirror, f, meta.get(f) or None)


def sync_add(
    db: Session,
    sheet: str,
    *,
    rule_no: str,
    formula: str,
    meta: dict,
) -> list[str]:
    """新增镜像行。rule_no 为空或权威源已存在时抛 ValueError。"""
    rule_no = (rule_no or "").strip()
    if not rule_no:
        raise ValueError("序号为空，无法同步权威源")
    if _find_mirror(db, sheet, rule_no) is not None:
        raise ValueError(f"序号 {rule_no} 在权威源中已存在")
    mirror = ReconAuditDetail(
        rule_sheet=sheet,
        rule_no=rule_no,
        standardized_formula=formula,
        raw_formula=formula,
    )
    _apply_meta(mirror, meta)
    db.add(mirror)
    db.flush()
    return []


def sync_update(
    db: Session,
    sheet: str,
    *,
    old_rule_no: str,
    new_rule_no: str,
    formula: str,
    meta: dict,
) -> list[str]:
    """更新镜像行（按旧 rule_no 定位）。

    - 镜像不存在：补建（自愈历史漏同步）并返回 warning
    - 改序号：新号与同 sheet 其它镜像冲突时抛 ValueError
    - 镜像 standardized != raw（存在标准化变换）：覆盖并返回 warning
    """
    warnings: list[str] = []
    old_rule_no = (old_rule_no or "").strip()
    new_rule_no = (new_rule_no or "").strip()
    if not new_rule_no:
        raise ValueError("序号为空，无法同步权威源")

    mirror = _find_mirror(db, sheet, old_rule_no)
    if mirror is None:
        warnings.append(f"权威源缺少 {sheet}/{old_rule_no} 镜像，已自动补建")
        logger.warning("[recon-sync] %s/%s 无镜像，upsert 补建", sheet, old_rule_no)
        mirror = ReconAuditDetail(
            rule_sheet=sheet,
            rule_no=old_rule_no,
            standardized_formula=formula,
            raw_formula=formula,
        )
        db.add(mirror)
        db.flush()
    elif new_rule_no != old_rule_no:
        clash = _find_mirror(db, sheet, new_rule_no)
        if clash is not None and clash.id != mirror.id:
            raise ValueError(f"序号 {new_rule_no} 在权威源中已存在")

    if (mirror.standardized_formula or "") != (mirror.raw_formula or ""):
        warnings.append(
            "该规则存在标准化变换（如 ROUND 包装/份额扩展），更新后已被 UI 公式覆盖"
        )

    mirror.rule_no = new_rule_no
    mirror.standardized_formula = formula
    mirror.raw_formula = formula
    _apply_meta(mirror, meta)
    db.flush()
    return warnings


def sync_delete(db: Session, sheet: str, *, rule_no: str) -> list[str]:
    """删除镜像行；不存在则记日志并幂等返回。"""
    rule_no = (rule_no or "").strip()
    mirror = _find_mirror(db, sheet, rule_no)
    if mirror is None:
        logger.warning("[recon-sync] 权威源无 %s/%s 镜像，跳过删除", sheet, rule_no)
        return []
    db.delete(mirror)
    db.flush()
    return []
