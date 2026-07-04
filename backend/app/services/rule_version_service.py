"""规则版本管理服务 —— 版本快照、差异对比、一键回滚 + 审批记录 + 发布状态机。

依据：docs/规则统一治理实施方案-策略A.md §2.7（状态机）/ §2.8.2（审批）/ §4.2 R6/R12

状态机：draft → active → deprecated → archived
回滚：以历史快照生成新递增版本，不修改历史快照（审计链不可变）。
审批：publish/enable/disable 需 rule_admin 发起 + reviewer 复核；rollback 由 admin 执行。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.orm import Session

from app.models.models import (
    UnifiedRule, RuleVersion, RuleApproval, RulesetRevision, RuleCategory,
    ClassificationRule, ExtractionRule, ComparisonRule, ReconciliationRule,
)


# ---- 状态机校验 ----

_VALID_TRANSITIONS: dict[str, set[str]] = {
    "draft": {"active", "archived"},
    "active": {"deprecated", "draft"},
    "deprecated": {"active", "archived"},
    "archived": set(),  # 终态，不可变更
}


def validate_status_transition(current: str, target: str) -> bool:
    """校验状态转换是否合法。"""
    return target in _VALID_TRANSITIONS.get(current, set())


# ---- 版本快照 ----

def create_version_snapshot(
    db: Session,
    rule: UnifiedRule,
    *,
    change_summary: str = "",
    changed_fields: list[str] | None = None,
    created_by: uuid.UUID | None = None,
) -> RuleVersion:
    """为规则创建新版本快照（行级锁 R12 预防并发）。

    快照包含规则主表 + 子表完整数据。
    """
    # 行级锁（SELECT ... FOR UPDATE），同一规则同时只有一个版本变更事务
    locked = db.query(UnifiedRule).filter(
        UnifiedRule.id == rule.id
    ).with_for_update().first()
    if locked is None:
        raise ValueError(f"规则不存在: {rule.id}")

    next_no = _next_version_no(db, rule.id)

    snapshot = _build_full_snapshot(db, rule)

    version = RuleVersion(
        id=uuid.uuid4(),
        rule_id=rule.id,
        version_no=next_no,
        snapshot=snapshot,
        change_summary=change_summary,
        changed_fields=changed_fields or [],
        created_by=created_by,
    )
    db.add(version)
    db.flush()  # 持久化以满足 current_version_id FK
    rule.current_version_id = version.id
    return version


def _build_full_snapshot(db: Session, rule: UnifiedRule) -> dict[str, Any]:
    """构建规则完整快照（主表 + 子表）。"""
    snap: dict[str, Any] = {
        "rule_id": str(rule.id),
        "code": rule.code,
        "name": rule.name,
        "rule_kind": rule.rule_kind,
        "severity": rule.severity,
        "enabled": rule.enabled,
        "status": rule.status,
        "source": rule.source,
        "engine_type": rule.engine_type,
        "engine_ref": rule.engine_ref,
        "priority": rule.priority,
        "description": rule.description,
        "applicable_fund_types": rule.applicable_fund_types,
        "excluded_fund_types": rule.excluded_fund_types,
        "applicable_fund_codes": rule.applicable_fund_codes,
        "excluded_fund_codes": rule.excluded_fund_codes,
        "skip_new_fund": rule.skip_new_fund,
    }

    # 子表
    if rule.rule_kind == "classification":
        sub = db.query(ClassificationRule).filter(
            ClassificationRule.rule_id == rule.id
        ).first()
        if sub:
            snap["classification_detail"] = {
                "classify_target": sub.classify_target,
                "keywords": sub.keywords,
                "output_value": sub.output_value,
                "priority": sub.priority,
                "production_enabled": sub.production_enabled,
            }
    elif rule.rule_kind == "extraction":
        sub = db.query(ExtractionRule).filter(
            ExtractionRule.rule_id == rule.id
        ).first()
        if sub:
            snap["extraction_detail"] = {
                "report_type": sub.report_type,
                "table_name": sub.table_name,
                "total_cols": sub.total_cols,
                "item_col": sub.item_col,
                "data_start_col": sub.data_start_col,
                "item_start_row": sub.item_start_row,
                "column_names": sub.column_names,
                "split_col": sub.split_col,
                "split_keyword": sub.split_keyword,
                "share_count": sub.share_count,
            }
    elif rule.rule_kind == "reconciliation":
        sub = db.query(ReconciliationRule).filter(
            ReconciliationRule.rule_id == rule.id
        ).first()
        if sub:
            snap["reconciliation_detail"] = {
                "recon_scope": sub.recon_scope,
                "formula": sub.formula,
                "raw_formula": sub.raw_formula,
                "problem_type": sub.problem_type,
                "rule_sheet": sub.rule_sheet,
                "rule_no": sub.rule_no,
                "remark": sub.remark,
            }

    return snap


def _next_version_no(db: Session, rule_id: uuid.UUID) -> int:
    """获取规则下一个版本号。"""
    latest = db.query(RuleVersion).filter(
        RuleVersion.rule_id == rule_id
    ).order_by(RuleVersion.version_no.desc()).first()
    return (latest.version_no + 1) if latest else 1


# ---- 版本列表与差异 ----

def list_versions(db: Session, rule_id: uuid.UUID) -> list[RuleVersion]:
    """列出规则的所有版本（按版本号降序）。"""
    return db.query(RuleVersion).filter(
        RuleVersion.rule_id == rule_id
    ).order_by(RuleVersion.version_no.desc()).all()


def diff_versions(v_old: RuleVersion, v_new: RuleVersion) -> dict[str, Any]:
    """对比两个版本快照的差异。

    返回 {field: {old: ..., new: ...}} 仅含变化字段。
    """
    old_snap = v_old.snapshot or {}
    new_snap = v_new.snapshot or {}
    diffs: dict[str, Any] = {}

    all_keys = set(old_snap.keys()) | set(new_snap.keys())
    for key in all_keys:
        old_val = old_snap.get(key)
        new_val = new_snap.get(key)
        if old_val != new_val:
            diffs[key] = {"old": old_val, "new": new_val}

    return diffs


# ---- 回滚 ----

def rollback_to_version(
    db: Session,
    rule_id: uuid.UUID,
    target_version_id: uuid.UUID,
    *,
    requested_by: uuid.UUID,
    reason: str,
) -> tuple[UnifiedRule, RuleVersion, RuleApproval]:
    """回滚到指定版本。

    不修改历史快照，而是以目标快照生成新的递增版本（§2.7 审计链不可变）。
    需 admin 权限（由调用方校验），必须填写原因。
    返回 (rule, new_version, approval)。
    """
    rule = db.query(UnifiedRule).filter(UnifiedRule.id == rule_id).first()
    if rule is None:
        raise ValueError(f"规则不存在: {rule_id}")

    target = db.query(RuleVersion).filter(
        RuleVersion.id == target_version_id,
        RuleVersion.rule_id == rule_id,
    ).first()
    if target is None:
        raise ValueError(f"目标版本不存在: {target_version_id}")

    # 以目标快照生成新版本
    next_no = _next_version_no(db, rule_id)
    new_version = RuleVersion(
        id=uuid.uuid4(),
        rule_id=rule_id,
        version_no=next_no,
        snapshot=target.snapshot,  # 复制目标快照内容
        change_summary=f"回滚到版本 v{target.version_no}：{reason}",
        changed_fields=["rollback"],
        created_by=requested_by,
    )
    db.add(new_version)
    db.flush()
    rule.current_version_id = new_version.id

    # 审批记录
    approval = RuleApproval(
        id=uuid.uuid4(),
        rule_id=rule_id,
        target_version_id=new_version.id,
        action="rollback",
        status="approved",  # admin 直接执行
        requested_by=requested_by,
        approved_by=requested_by,  # admin 自审
        reason=reason,
        decided_at=datetime.now(timezone.utc),
    )
    db.add(approval)

    # 递增全局修订号（触发 worker 刷新）
    _increment_ruleset_revision(db, requested_by, f"规则 {rule.code} 回滚到 v{target.version_no}")

    db.commit()
    return rule, new_version, approval


# ---- 发布状态机 ----

def publish_rule(
    db: Session,
    rule_id: uuid.UUID,
    *,
    requested_by: uuid.UUID,
    approved_by: uuid.UUID,
    reason: str = "",
) -> tuple[UnifiedRule, RuleApproval]:
    """发布规则 draft → active。

    需 rule_admin 发起 + reviewer 复核（双人原则，提交人≠复核人）。
    发布前必须通过语法校验、适用范围校验、至少 1 个测试用例（阶段四实现）。
    """
    rule = db.query(UnifiedRule).filter(UnifiedRule.id == rule_id).first()
    if rule is None:
        raise ValueError(f"规则不存在: {rule_id}")

    if not validate_status_transition(rule.status, "active"):
        raise ValueError(f"非法状态转换: {rule.status} → active")

    if requested_by == approved_by:
        raise ValueError("提交人与复核人不能相同（双人原则）")

    # 创建版本快照
    create_version_snapshot(
        db, rule,
        change_summary=f"发布：{reason}" if reason else "发布到 active",
        changed_fields=["status"],
        created_by=requested_by,
    )

    rule.status = "active"

    # 审批记录
    approval = RuleApproval(
        id=uuid.uuid4(),
        rule_id=rule_id,
        target_version_id=rule.current_version_id,
        action="publish",
        status="approved",
        requested_by=requested_by,
        approved_by=approved_by,
        reason=reason,
        decided_at=datetime.now(timezone.utc),
    )
    db.add(approval)

    _increment_ruleset_revision(db, requested_by, f"规则 {rule.code} 发布")

    db.commit()
    return rule, approval


def disable_rule(
    db: Session,
    rule_id: uuid.UUID,
    *,
    requested_by: uuid.UUID,
    approved_by: uuid.UUID,
    reason: str = "",
) -> tuple[UnifiedRule, RuleApproval]:
    """禁用 active 规则（enabled=false）。"""
    rule = db.query(UnifiedRule).filter(UnifiedRule.id == rule_id).first()
    if rule is None:
        raise ValueError(f"规则不存在: {rule_id}")

    if not rule.enabled:
        raise ValueError("规则已禁用")

    if requested_by == approved_by:
        raise ValueError("提交人与复核人不能相同")

    create_version_snapshot(
        db, rule,
        change_summary=f"禁用：{reason}",
        changed_fields=["enabled"],
        created_by=requested_by,
    )

    rule.enabled = False

    approval = RuleApproval(
        id=uuid.uuid4(),
        rule_id=rule_id,
        target_version_id=rule.current_version_id,
        action="disable",
        status="approved",
        requested_by=requested_by,
        approved_by=approved_by,
        reason=reason,
        decided_at=datetime.now(timezone.utc),
    )
    db.add(approval)

    _increment_ruleset_revision(db, requested_by, f"规则 {rule.code} 禁用")

    db.commit()
    return rule, approval


def enable_rule(
    db: Session,
    rule_id: uuid.UUID,
    *,
    requested_by: uuid.UUID,
    approved_by: uuid.UUID,
    reason: str = "",
) -> tuple[UnifiedRule, RuleApproval]:
    """启用规则（enabled=true）。"""
    rule = db.query(UnifiedRule).filter(UnifiedRule.id == rule_id).first()
    if rule is None:
        raise ValueError(f"规则不存在: {rule_id}")

    if rule.enabled:
        raise ValueError("规则已启用")

    if requested_by == approved_by:
        raise ValueError("提交人与复核人不能相同")

    create_version_snapshot(
        db, rule,
        change_summary=f"启用：{reason}",
        changed_fields=["enabled"],
        created_by=requested_by,
    )

    rule.enabled = True

    approval = RuleApproval(
        id=uuid.uuid4(),
        rule_id=rule_id,
        target_version_id=rule.current_version_id,
        action="enable",
        status="approved",
        requested_by=requested_by,
        approved_by=approved_by,
        reason=reason,
        decided_at=datetime.now(timezone.utc),
    )
    db.add(approval)

    _increment_ruleset_revision(db, requested_by, f"规则 {rule.code} 启用")

    db.commit()
    return rule, approval


def archive_rule(
    db: Session,
    rule_id: uuid.UUID,
    *,
    requested_by: uuid.UUID,
    reason: str = "",
) -> tuple[UnifiedRule, RuleApproval]:
    """归档规则（status=archived，不可恢复）。需 admin。"""
    rule = db.query(UnifiedRule).filter(UnifiedRule.id == rule_id).first()
    if rule is None:
        raise ValueError(f"规则不存在: {rule_id}")

    if not validate_status_transition(rule.status, "archived"):
        raise ValueError(f"非法状态转换: {rule.status} → archived")

    create_version_snapshot(
        db, rule,
        change_summary=f"归档：{reason}",
        changed_fields=["status"],
        created_by=requested_by,
    )

    rule.status = "archived"

    approval = RuleApproval(
        id=uuid.uuid4(),
        rule_id=rule_id,
        target_version_id=rule.current_version_id,
        action="archive",
        status="approved",
        requested_by=requested_by,
        approved_by=requested_by,
        reason=reason,
        decided_at=datetime.now(timezone.utc),
    )
    db.add(approval)

    _increment_ruleset_revision(db, requested_by, f"规则 {rule.code} 归档")

    db.commit()
    return rule, approval


# ---- 全局修订号 ----

def _increment_ruleset_revision(
    db: Session,
    changed_by: uuid.UUID | None,
    reason: str,
) -> int:
    """递增全局修订号，触发 worker 缓存刷新。

    返回新 revision 值。
    """
    rev = db.query(RulesetRevision).filter(RulesetRevision.id == 1).first()
    if rev is None:
        rev = RulesetRevision(id=1, revision=0)
        db.add(rev)
        db.flush()
    rev.revision += 1
    rev.changed_by = changed_by
    rev.change_reason = reason
    rev.changed_at = datetime.now(timezone.utc)
    db.flush()
    return rev.revision


def get_current_ruleset_revision(db: Session) -> int:
    """获取当前全局修订号。"""
    rev = db.query(RulesetRevision).filter(RulesetRevision.id == 1).first()
    return rev.revision if rev else 0


# ---- 审批记录查询 ----

def list_approvals(
    db: Session, rule_id: uuid.UUID | None = None
) -> list[RuleApproval]:
    """查询审批记录。"""
    query = db.query(RuleApproval)
    if rule_id:
        query = query.filter(RuleApproval.rule_id == rule_id)
    return query.order_by(RuleApproval.created_at.desc()).all()
