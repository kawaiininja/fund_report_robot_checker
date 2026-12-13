"""Analytics 问题分类与 SQL 聚合"""

from sqlalchemy import case, func
from sqlalchemy.orm import Session

from ..models.models import AuditIssue, Rule

SOURCE_LABEL_MAP = {
    "rule": "规则引擎",
    "data_validator": "数值比对",
    "ai_audit": "文字表述",
    "manual": "人工标注",
    "banned_word": "文字表述",
    "huaanwork_compliance": "文字表述",
    "huaanwork_typo": "文字表述",
}

ELEMENT_LABEL_MAP = {
    "data": "数值比对",
    "text": "文字表述",
    "mixed": "跨期比对",
    "format": "格式规范",
}

CATEGORY_LABEL_MAP = {
    "持仓校验": "数值比对",
    "净值校验": "数值比对",
    "披露合规": "文字表述",
    "格式规范": "格式规范",
    "cross_period": "跨期比对",
    "cross_document": "跨期比对",
    "in_document": "数值比对",
    "internal": "数值比对",
    "text_compliance": "文字表述",
    "compliance": "文字合规",
    "expression_match": "表述匹配",
    "text_match": "表述匹配",
    "period_comparison": "跨期比对",
}

CORE_TYPES = ["数值比对", "文字表述", "格式规范", "跨期比对"]
VALID_SEVERITIES = ("danger", "warning", "info")
EXCLUDED_STATUSES = ("已忽略", "已关闭", "已撤回")


def _type_label_expr():
    """与 Python _get_type_label 等价的 SQL case 链（source → element → category → 原值 → 其他）"""
    clauses: list[tuple] = []
    for key, label in SOURCE_LABEL_MAP.items():
        clauses.append((AuditIssue.issue_source == key, label))
    for key, label in ELEMENT_LABEL_MAP.items():
        clauses.append((AuditIssue.element_type == key, label))
    for key, label in CATEGORY_LABEL_MAP.items():
        clauses.append((Rule.category == key, label))
    clauses.append((Rule.category.isnot(None), Rule.category))
    return case(*clauses, else_="其他")


def _severity_expr():
    return case(
        (AuditIssue.severity.in_(VALID_SEVERITIES), AuditIssue.severity),
        else_="info",
    )


def compute_issue_distribution(db: Session, exclude_closed: bool = True) -> dict:
    """问题类型分布：severity 汇总 + 类型 × severity 堆叠（SQL 聚合，不拉全表）"""
    base_q = db.query(AuditIssue)
    if exclude_closed:
        base_q = base_q.filter(~AuditIssue.status.in_(EXCLUDED_STATUSES))

    severity_rows = (
        base_q.with_entities(AuditIssue.severity, func.count().label("count"))
        .group_by(AuditIssue.severity)
        .all()
    )
    distribution = {r.severity: r.count for r in severity_rows}

    type_label = _type_label_expr()
    severity_label = _severity_expr()

    stacked_rows = (
        base_q.outerjoin(Rule, AuditIssue.rule_id == Rule.id)
        .with_entities(
            type_label.label("type"),
            severity_label.label("severity"),
            func.count().label("count"),
        )
        .group_by(type_label, severity_label)
        .all()
    )

    source_groups: dict[str, dict] = {}
    for row in stacked_rows:
        label = row.type
        if label not in source_groups:
            source_groups[label] = {"type": label, "danger": 0, "warning": 0, "info": 0}
        source_groups[label][row.severity] += row.count

    for core_label in CORE_TYPES:
        if core_label not in source_groups:
            source_groups[core_label] = {
                "type": core_label,
                "danger": 0,
                "warning": 0,
                "info": 0,
            }

    ordered: list[dict] = []
    for label in CORE_TYPES:
        if label in source_groups:
            ordered.append(source_groups.pop(label))
    for _label, data in sorted(source_groups.items()):
        ordered.append(data)

    return {"distribution": distribution, "stacked_by_source": ordered}
