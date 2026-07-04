"""issue 回填核心逻辑 —— 回填历史 audit_issue 的 unified_rule_id。

核心逻辑在此（非数字模块），CLI 入口在 007_backfill_issue_rule_refs.py。
"""
import uuid

from sqlalchemy.orm import Session

from app.models.models import AuditIssue, UnifiedRule, Rule, RuleConfig


def _build_code_mapping(db: Session) -> dict[str, str]:
    """构建映射 {旧规则标识: unified_rule_id}。"""
    mapping: dict[str, str] = {}

    for r in db.query(Rule).all():
        ur = db.query(UnifiedRule).filter(UnifiedRule.code == r.code).first()
        if ur:
            mapping[str(r.id)] = str(ur.id)

    for rc in db.query(RuleConfig).all():
        ur = db.query(UnifiedRule).filter(UnifiedRule.code == rc.rule_code).first()
        if ur:
            mapping[f"config:{rc.rule_code}"] = str(ur.id)

    return mapping


def backfill_issues(db: Session) -> dict[str, int]:
    """回填历史 issue 的 unified_rule_id。返回统计。"""
    stats = {"total": 0, "backfilled": 0, "already_set": 0, "no_match": 0}

    mapping = _build_code_mapping(db)

    issues = db.query(AuditIssue).filter(
        AuditIssue.unified_rule_id.is_(None),
        AuditIssue.rule_id.isnot(None),
    ).all()

    stats["total"] = len(issues)

    for issue in issues:
        old_rule_id = str(issue.rule_id) if issue.rule_id else ""
        unified_id = mapping.get(old_rule_id)

        if unified_id:
            issue.unified_rule_id = uuid.UUID(unified_id)
            stats["backfilled"] += 1
        else:
            stats["no_match"] += 1

    already = db.query(AuditIssue).filter(
        AuditIssue.unified_rule_id.isnot(None)
    ).count()
    stats["already_set"] = already

    db.commit()
    return stats
