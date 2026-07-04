"""audit_issue 规则引用兼容 resolver

兼容期内旧 issue 仅有 rule_id（指向旧 Rule 表），新 issue 写入 unified_rule_id +
rule_version_id。本模块提供统一查询口径：优先 unified_rule_id，缺失时回退旧 rule_id。

依据：docs/规则统一治理实施方案-策略A.md §2.6 / §4.2 R13 预防。
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from sqlalchemy.orm import Session
    from app.models.models import AuditIssue


@dataclass(frozen=True)
class ResolvedRuleRef:
    """issue 关联规则的统一解析结果。"""
    unified_rule_id: uuid.UUID | None
    rule_version_id: uuid.UUID | None
    legacy_rule_id: uuid.UUID | None
    rule_code: str | None
    rule_name: str | None
    is_legacy: bool  # True 表示仅有旧 rule_id，未迁移到统一规则


def resolve_issue_rule(db: "Session", issue: "AuditIssue") -> ResolvedRuleRef:
    """解析单个 issue 的规则引用，优先 unified_rule_id，回退旧 rule_id。

    返回 ResolvedRuleRef，is_legacy=True 表示该 issue 仍引用旧 Rule 表。
    """
    # 优先统一规则
    if issue.unified_rule_id is not None:
        from app.models.models import UnifiedRule
        ur = db.query(UnifiedRule).filter(UnifiedRule.id == issue.unified_rule_id).first()
        if ur is not None:
            return ResolvedRuleRef(
                unified_rule_id=ur.id,
                rule_version_id=issue.rule_version_id,
                legacy_rule_id=issue.rule_id,
                rule_code=ur.code,
                rule_name=ur.name,
                is_legacy=False,
            )
        # unified_rule_id 指向的规则已被归档删除（理论上不发生），回退旧引用
        return ResolvedRuleRef(
            unified_rule_id=issue.unified_rule_id,
            rule_version_id=issue.rule_version_id,
            legacy_rule_id=issue.rule_id,
            rule_code=None,
            rule_name=None,
            is_legacy=issue.rule_id is not None,
        )

    # 回退旧 Rule 表
    if issue.rule_id is not None:
        from app.models.models import Rule
        r = db.query(Rule).filter(Rule.id == issue.rule_id).first()
        if r is not None:
            return ResolvedRuleRef(
                unified_rule_id=None,
                rule_version_id=None,
                legacy_rule_id=r.id,
                rule_code=r.code,
                rule_name=r.name,
                is_legacy=True,
            )

    # 无任何规则引用（手工录入或来源未关联规则）
    return ResolvedRuleRef(
        unified_rule_id=None,
        rule_version_id=None,
        legacy_rule_id=None,
        rule_code=None,
        rule_name=None,
        is_legacy=False,
    )


def resolve_issues_rules(
    db: "Session", issues: list["AuditIssue"]
) -> dict[uuid.UUID, ResolvedRuleRef]:
    """批量解析多个 issue 的规则引用，返回 {issue_id: ResolvedRuleRef}。

    预加载 UnifiedRule / Rule 减少逐条查询，适合列表页统计场景。
    """
    if not issues:
        return {}

    from app.models.models import UnifiedRule, Rule

    unified_ids = {i.unified_rule_id for i in issues if i.unified_rule_id is not None}
    legacy_ids = {i.rule_id for i in issues if i.rule_id is not None}

    unified_map: dict[uuid.UUID, UnifiedRule] = {}
    legacy_map: dict[uuid.UUID, Rule] = {}

    if unified_ids:
        for ur in db.query(UnifiedRule).filter(UnifiedRule.id.in_(unified_ids)).all():
            unified_map[ur.id] = ur
    if legacy_ids:
        for r in db.query(Rule).filter(Rule.id.in_(legacy_ids)).all():
            legacy_map[r.id] = r

    result: dict[uuid.UUID, ResolvedRuleRef] = {}
    for issue in issues:
        if issue.unified_rule_id is not None:
            ur = unified_map.get(issue.unified_rule_id)
            if ur is not None:
                result[issue.id] = ResolvedRuleRef(
                    unified_rule_id=ur.id,
                    rule_version_id=issue.rule_version_id,
                    legacy_rule_id=issue.rule_id,
                    rule_code=ur.code,
                    rule_name=ur.name,
                    is_legacy=False,
                )
                continue
        if issue.rule_id is not None:
            r = legacy_map.get(issue.rule_id)
            if r is not None:
                result[issue.id] = ResolvedRuleRef(
                    unified_rule_id=None,
                    rule_version_id=None,
                    legacy_rule_id=r.id,
                    rule_code=r.code,
                    rule_name=r.name,
                    is_legacy=True,
                )
                continue
        result[issue.id] = ResolvedRuleRef(
            unified_rule_id=issue.unified_rule_id,
            rule_version_id=issue.rule_version_id,
            legacy_rule_id=issue.rule_id,
            rule_code=None,
            rule_name=None,
            is_legacy=False,
        )
    return result
