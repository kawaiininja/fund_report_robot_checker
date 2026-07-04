"""统一规则注册表服务 —— 聚合四套规则来源为统一视图。

四套来源（依据 docs/规则统一治理实施方案-策略A.md §2.6.3）：
1. DB UnifiedRule 表 —— 阶段一暂无数据，接口就绪
2. DB Rule 表（旧）—— source=db, engine_type=regex/dsl
3. DB RuleConfig 表 —— source=db, engine_type=dsl
4. @register_rule Python 规则 —— source=python, engine_type=python_decorator
5. UFA Excel 规则 —— source=excel_import, engine_type=ufa_ast（通过 UFARulesManager 统计）

阶段一仅提供"只读聚合查询 + 分类计数"，不改变现有执行路径。
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from app.models.models import (
    Rule, RuleConfig, RuleCategory, UnifiedRule,
)


@dataclass(frozen=True)
class AggregatedRule:
    """聚合后的统一规则视图（跨来源）。"""
    id: str
    category_id: str | None
    category_code: str | None
    rule_kind: str
    code: str
    name: str
    description: str | None
    severity: str
    enabled: bool
    status: str
    source: str
    engine_type: str
    engine_ref: str | None
    priority: int
    source_fingerprint: str | None
    current_version_id: str | None
    created_at: str | None


# ---- 旧 Rule 表 → rule_kind 映射 ----
# 旧 Rule.category 是自由文本，需映射到统一 rule_kind。
# 依据现有 seed 数据和 legacy_engine 注册分类推导。
_LEGACY_RULE_CATEGORY_TO_KIND = {
    "净值校验": "comparison",
    "持仓校验": "comparison",
    "披露合规": "reconciliation",
    "文字表述": "reconciliation",
    "禁用词": "reconciliation",
    "限用词": "reconciliation",
    "模板完整性": "reconciliation",
}


def _legacy_category_to_kind(category: str) -> str:
    """旧 Rule.category → rule_kind 映射，未知分类默认 reconciliation。"""
    return _LEGACY_RULE_CATEGORY_TO_KIND.get(category, "reconciliation")


def _legacy_category_to_unified_code(category: str) -> str | None:
    """旧 Rule.category → 统一分类树 code 映射（用于挂载到分类节点）。"""
    # 文字表述类挂到"文字表述规则"节点下
    if category in ("禁用词", "限用词", "模板完整性"):
        return f"文字表述规则.{category}"
    if category in ("净值校验", "持仓校验"):
        return "数据比对规则.数值容差"
    if category == "披露合规":
        return "一致性校验规则.文档内"
    return None  # 未匹配的旧规则不挂载到分类树，但可在统一列表中查询


def _fingerprint(content: str) -> str:
    """生成 source_fingerprint（md5，用于漂移检测）。"""
    return hashlib.md5(content.encode("utf-8")).hexdigest()[:32]


def _aggregate_unified_rules(db: Session) -> list[AggregatedRule]:
    """聚合 DB UnifiedRule 表（阶段一通常为空，但接口就绪）。"""
    result: list[AggregatedRule] = []
    for ur in db.query(UnifiedRule).all():
        cat_code = None
        if ur.category_id:
            cat = db.query(RuleCategory).filter(RuleCategory.id == ur.category_id).first()
            if cat:
                cat_code = cat.code
        result.append(AggregatedRule(
            id=str(ur.id),
            category_id=str(ur.category_id) if ur.category_id else None,
            category_code=cat_code,
            rule_kind=ur.rule_kind,
            code=ur.code,
            name=ur.name,
            description=ur.description,
            severity=ur.severity,
            enabled=ur.enabled,
            status=ur.status,
            source=ur.source,
            engine_type=ur.engine_type,
            engine_ref=ur.engine_ref,
            priority=ur.priority,
            source_fingerprint=ur.source_fingerprint,
            current_version_id=str(ur.current_version_id) if ur.current_version_id else None,
            created_at=ur.created_at.isoformat() if ur.created_at else None,
        ))
    return result


def _aggregate_legacy_rules(db: Session) -> list[AggregatedRule]:
    """聚合旧 Rule 表（source=db, engine_type=regex）。"""
    result: list[AggregatedRule] = []
    for r in db.query(Rule).all():
        result.append(AggregatedRule(
            id=str(r.id),
            category_id=None,
            category_code=_legacy_category_to_unified_code(r.category),
            rule_kind=_legacy_category_to_kind(r.category),
            code=r.code,
            name=r.name,
            description=r.description,
            severity=r.severity,
            enabled=r.enabled,
            status="active",  # 旧表无状态字段，视为 active
            source="db",
            engine_type="regex",
            engine_ref=r.expression,
            priority=0,
            source_fingerprint=_fingerprint(f"{r.code}:{r.expression or ''}"),
            current_version_id=None,
            created_at=r.created_at.isoformat() if r.created_at else None,
        ))
    return result


def _aggregate_rule_configs(db: Session) -> list[AggregatedRule]:
    """聚合 RuleConfig 表（source=db, engine_type=dsl）。"""
    result: list[AggregatedRule] = []
    for rc in db.query(RuleConfig).all():
        result.append(AggregatedRule(
            id=str(rc.id),
            category_id=None,
            category_code="数据比对规则.数值容差",  # DSL 规则通常为数值比对类
            rule_kind="comparison",
            code=rc.rule_code,
            name=rc.name,
            description=rc.description,
            severity=rc.severity,
            enabled=rc.enabled,
            status="active",
            source="db",
            engine_type="dsl",
            engine_ref=rc.dsl_expression,
            priority=0,
            source_fingerprint=_fingerprint(f"{rc.rule_code}:{rc.dsl_expression or ''}"),
            current_version_id=None,
            created_at=rc.created_at.isoformat() if rc.created_at else None,
        ))
    return result


def _aggregate_ufa_rules(db: Session | None = None) -> list[AggregatedRule]:
    """聚合 UFA Excel 规则（source=excel_import, engine_type=ufa_ast）。

    若 DB UnifiedRule 表已存在 source=excel_import 的落库规则，则直接跳过内存快照，
    避免同一规则被双重计算（DB 为单一真相源，内存快照仅作 fallback）。
    """
    from app.services.ufa.rules_manager import get_ufa_rules_manager

    # DB 已有 UFA 落库规则时，不再从内存快照重复返回
    if db is not None:
        from app.models.models import UnifiedRule
        db_ufa_count = db.query(UnifiedRule).filter(
            UnifiedRule.source == "excel_import"
        ).count()
        if db_ufa_count > 0:
            return []

    manager = get_ufa_rules_manager()
    result: list[AggregatedRule] = []
    try:
        snapshot = manager._snapshot  # noqa: SLF001 —— 阶段一计数需读取快照
        if snapshot is None:
            return result
        # 当期勾稽规则
        for rule in snapshot.get_reconciliation_rules("current"):
            result.append(AggregatedRule(
                id=f"ufa:current:{rule.rule_sheet}:{rule.rule_no}",
                category_id=None,
                category_code="一致性校验规则.文档内",
                rule_kind="reconciliation",
                code=f"UFA-C-{rule.rule_no}",
                name=rule.rule_name if hasattr(rule, "rule_name") else f"当期勾稽{rule.rule_no}",
                description=rule.formula,
                severity="warning",
                enabled=True,
                status="active",
                source="excel_import",
                engine_type="ufa_ast",
                engine_ref=rule.formula,
                priority=0,
                source_fingerprint=_fingerprint(f"current:{rule.rule_no}:{rule.formula}"),
                current_version_id=None,
                created_at=None,
            ))
        # 跨期勾稽规则
        cross_rules = snapshot.reconciliation_by_scope.get("跨期勾稽", [])
        for rule in cross_rules:
            result.append(AggregatedRule(
                id=f"ufa:cross:{rule.rule_sheet}:{rule.rule_no}",
                category_id=None,
                category_code="一致性校验规则.跨期",
                rule_kind="reconciliation",
                code=f"UFA-X-{rule.rule_no}",
                name=rule.rule_name if hasattr(rule, "rule_name") else f"跨期勾稽{rule.rule_no}",
                description=rule.formula,
                severity="warning",
                enabled=True,
                status="active",
                source="excel_import",
                engine_type="ufa_ast",
                engine_ref=rule.formula,
                priority=0,
                source_fingerprint=_fingerprint(f"cross:{rule.rule_no}:{rule.formula}"),
                current_version_id=None,
                created_at=None,
            ))
    except Exception:
        # UFA 未加载或异常时不影响聚合查询，返回空列表
        pass
    return result


def list_aggregated_rules(
    db: Session,
    *,
    category_code: str | None = None,
    rule_kind: str | None = None,
    source: str | None = None,
    enabled: bool | None = None,
    search: str | None = None,
    page: int = 1,
    page_size: int = 50,
) -> tuple[list[AggregatedRule], int]:
    """聚合查询四来源规则，返回 (分页列表, 总数)。"""
    all_rules: list[AggregatedRule] = []
    all_rules.extend(_aggregate_unified_rules(db))
    all_rules.extend(_aggregate_legacy_rules(db))
    all_rules.extend(_aggregate_rule_configs(db))

    all_rules.extend(_aggregate_ufa_rules(db))

    # 过滤
    filtered = []
    search_lower = search.lower().strip() if search else None
    for r in all_rules:
        if category_code and r.category_code != category_code:
            continue
        if rule_kind and r.rule_kind != rule_kind:
            continue
        if source and r.source != source:
            continue
        if enabled is not None and r.enabled != enabled:
            continue
        if search_lower:
            if (search_lower not in (r.name or "").lower()
                    and search_lower not in (r.code or "").lower()):
                continue
        filtered.append(r)

    # 按 code 排序
    filtered.sort(key=lambda x: x.code)

    total = len(filtered)
    start = (page - 1) * page_size
    end = start + page_size
    return filtered[start:end], total


def get_category_tree(db: Session) -> dict[str, Any]:
    """返回分类树 + 各节点真实规则计数。

    返回格式：
    {
        "total": 22,  # 全部规则总数
        "nodes": [
            {"id": ..., "code": "报告分类规则", "name": ..., "count": 5, "children": [...]},
            ...
        ]
    }
    """
    # 聚合全部规则用于计数
    all_rules: list[AggregatedRule] = []
    all_rules.extend(_aggregate_unified_rules(db))
    all_rules.extend(_aggregate_legacy_rules(db))
    all_rules.extend(_aggregate_rule_configs(db))

    all_rules.extend(_aggregate_ufa_rules(db))

    # 按 category_code 统计
    count_by_code: dict[str, int] = {}
    for r in all_rules:
        if r.category_code:
            count_by_code[r.category_code] = count_by_code.get(r.category_code, 0) + 1

    # 查询分类树
    categories = db.query(RuleCategory).order_by(RuleCategory.sort_order).all()
    cat_by_id = {c.id: c for c in categories}

    # 构建树
    tops: list[dict[str, Any]] = []
    for cat in categories:
        if cat.parent_id is not None:
            continue  # 只处理一级节点
        node = _build_category_node(cat, categories, count_by_code)
        tops.append(node)

    # total 与 list_aggregated_rules 保持同一口径（全部规则数，含未挂分类的）
    total = len(all_rules)
    return {"total": total, "nodes": tops}


def _build_category_node(
    cat: RuleCategory,
    all_categories: list[RuleCategory],
    count_by_code: dict[str, int],
) -> dict[str, Any]:
    """递归构建分类树节点（含真实计数）。"""
    children = [
        _build_category_node(c, all_categories, count_by_code)
        for c in all_categories
        if c.parent_id == cat.id
    ]
    # 自身计数 + 子节点计数合计
    own_count = count_by_code.get(cat.code, 0)
    children_count = sum(c["count"] for c in children)
    return {
        "id": str(cat.id),
        "code": cat.code,
        "name": cat.name,
        "icon": cat.icon,
        "rule_kind": cat.rule_kind,
        "sort_order": cat.sort_order,
        "count": own_count + children_count,
        "children": children,
    }
