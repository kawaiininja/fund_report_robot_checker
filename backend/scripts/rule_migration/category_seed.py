"""分类树 seed 核心逻辑 —— 初始化 rule_category 表 6 大一级分类及其子节点。

依据：
- docs/规则统一治理实施方案-策略A.md §6.5 前端页面分类挂载映射
- frontend/src/views/RulesView.vue ruleCategories 硬编码（需与 DB 一致）

幂等：重复执行不产生重复行，已存在的节点仅更新 name/icon/sort_order。
"""
import uuid

from sqlalchemy.orm import Session

from app.models.models import RuleCategory


# 分类树定义（与前端 RulesView.vue ruleCategories 一致 + §6.5 rule_kind 约束）
# 根节点 'all'（全部规则）不落库，仅前端聚合用
CATEGORIES = [
    {
        "code": "报告分类规则",
        "name": "报告分类规则",
        "icon": "🏷️",
        "rule_kind": "classification",
        "sort_order": 1,
        "children": [
            {"code": "报告分类规则.基金类型识别", "name": "基金类型识别", "rule_kind": "classification"},
            {"code": "报告分类规则.报告类型识别", "name": "报告类型识别", "rule_kind": "classification"},
        ],
    },
    {
        "code": "字段抽取规则",
        "name": "字段抽取规则",
        "icon": "📝",
        "rule_kind": "extraction",
        "sort_order": 2,
        "children": [
            {"code": "字段抽取规则.表格数据", "name": "表格数据", "rule_kind": "extraction"},
            {"code": "字段抽取规则.文本段落", "name": "文本段落", "rule_kind": "extraction"},
        ],
    },
    {
        "code": "数据比对规则",
        "name": "数据比对规则",
        "icon": "🔢",
        "rule_kind": "comparison",
        "sort_order": 3,
        "children": [
            {"code": "数据比对规则.数值容差", "name": "数值容差", "rule_kind": "comparison"},
            {"code": "数据比对规则.字段映射", "name": "字段映射", "rule_kind": "comparison"},
        ],
    },
    {
        "code": "一致性校验规则",
        "name": "一致性校验规则",
        "icon": "🔗",
        "rule_kind": "reconciliation",
        "sort_order": 4,
        "children": [
            {"code": "一致性校验规则.文档内", "name": "文档内", "rule_kind": "reconciliation"},
            {"code": "一致性校验规则.跨文档", "name": "跨文档", "rule_kind": "reconciliation"},
            {"code": "一致性校验规则.跨期", "name": "跨期", "rule_kind": "reconciliation"},
        ],
    },
    {
        "code": "文字表述规则",
        "name": "文字表述规则",
        "icon": "📐",
        "rule_kind": None,  # 复用现有 Rule 表，按 category 字段过滤，无固定 rule_kind
        "sort_order": 5,
        "children": [
            {"code": "文字表述规则.禁用词", "name": "禁用词", "rule_kind": None},
            {"code": "文字表述规则.限用词", "name": "限用词", "rule_kind": None},
            {"code": "文字表述规则.模板完整性", "name": "模板完整性", "rule_kind": None},
        ],
    },
    {
        "code": "特殊基金规则",
        "name": "特殊基金规则",
        "icon": "⭐",
        "rule_kind": None,  # 复用 @register_rule，engine_type=python_decorator
        "sort_order": 6,
        "children": [
            {"code": "特殊基金规则.货币型", "name": "货币型", "rule_kind": None},
            {"code": "特殊基金规则.ETF指数", "name": "ETF/指数", "rule_kind": None},
            {"code": "特殊基金规则.QDII", "name": "QDII", "rule_kind": None},
        ],
    },
]


def _upsert_category(
    db: Session,
    code: str,
    name: str,
    icon: str | None,
    rule_kind: str | None,
    sort_order: int,
    parent_id: uuid.UUID | None = None,
) -> RuleCategory:
    """幂等 upsert：按 code 查找，存在则更新，不存在则新建。"""
    cat = db.query(RuleCategory).filter(RuleCategory.code == code).first()
    if cat is None:
        cat = RuleCategory(
            id=uuid.uuid4(),
            code=code,
            name=name,
            icon=icon,
            rule_kind=rule_kind,
            sort_order=sort_order,
            parent_id=parent_id,
        )
        db.add(cat)
    else:
        cat.name = name
        cat.icon = icon
        cat.rule_kind = rule_kind
        cat.sort_order = sort_order
        cat.parent_id = parent_id
    db.flush()
    return cat


def seed_categories(db: Session | None = None) -> int:
    """写入 6 大一级分类及 16 个子节点。返回写入的节点总数。

    db 为 None 时自建 Session；否则复用调用方 Session（不自行 commit）。
    """
    own_session = db is None
    if own_session:
        from app.core.database import SessionLocal
        db = SessionLocal()
    try:
        count = 0
        for top in CATEGORIES:
            parent = _upsert_category(
                db,
                code=top["code"],
                name=top["name"],
                icon=top["icon"],
                rule_kind=top["rule_kind"],
                sort_order=top["sort_order"],
            )
            count += 1
            for i, child in enumerate(top["children"], start=1):
                _upsert_category(
                    db,
                    code=child["code"],
                    name=child["name"],
                    icon=None,
                    rule_kind=child["rule_kind"],
                    sort_order=i,
                    parent_id=parent.id,
                )
                count += 1
        if own_session:
            db.commit()
        return count
    finally:
        if own_session:
            db.close()
