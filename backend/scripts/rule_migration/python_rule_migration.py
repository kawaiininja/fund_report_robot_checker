"""Python 规则元数据迁移 —— 将 @register_rule 注册的规则元数据写入 DB。

依据：docs/规则统一治理实施方案-策略A.md §7.1 006_migrate_python_rules.py

仅迁移元数据（code/name/category/engine_ref），执行仍走 @register_rule 装饰器。
source=python, engine_type=python_decorator。
幂等：相同 code 的规则不重复导入。
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.models.models import UnifiedRule, RuleCategory


@dataclass
class PythonRuleMigrationResult:
    """Python 规则元数据迁移结果。"""
    total: int = 0
    imported: int = 0
    skipped: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)


def _python_category_to_unified_code(category: str) -> str | None:
    """Python 注册分类 → 统一分类树 code。"""
    mapping = {
        "fund_type": "报告分类规则.基金类型识别",
        "money_market": "特殊基金规则.货币型",
        "index": "特殊基金规则.ETF指数",
        "qdii": "特殊基金规则.QDII",
        "cross_period": "一致性校验规则.跨期",
        "financial_statement": "一致性校验规则.文档内",
    }
    return mapping.get(category)


def _python_category_to_kind(category: str) -> str:
    """Python 注册分类 → rule_kind。"""
    mapping = {
        "basic": "reconciliation",
        "disclosure": "reconciliation",
        "financial_statement": "reconciliation",
        "extracted_data": "comparison",
        "fund_type": "classification",
        "general": "reconciliation",
        "equity": "reconciliation",
        "bond": "reconciliation",
        "index": "reconciliation",
        "money_market": "reconciliation",
        "qdii": "reconciliation",
        "quarterly": "reconciliation",
        "annual": "reconciliation",
        "holder": "reconciliation",
        "cross_period": "reconciliation",
    }
    return mapping.get(category, "reconciliation")


def migrate_python_rules(db: Session) -> PythonRuleMigrationResult:
    """将 @register_rule 注册的规则元数据写入 DB。"""
    try:
        # 确保规则已注册
        import app.services.rules.basic  # noqa: F401
        import app.services.rules.fund_type_rules  # noqa: F401
        import app.services.rules.supplemental  # noqa: F401
        import app.services.rules.disclosure_rules  # noqa: F401
        import app.services.rules.extracted_data_rules  # noqa: F401
        import app.services.rules.financial_statement_rules  # noqa: F401
        import app.services.rules.fund_type_specific_rules  # noqa: F401
        from app.services.rules.registry import registry
    except ModuleNotFoundError:
        # If python rules were retired/deleted under Strategy A, return empty result
        return PythonRuleMigrationResult()

    result = PythonRuleMigrationResult()

    for func_name, fn in registry.rules.items():
        result.total += 1
        try:
            category = registry.rule_categories.get(func_name, "general")
            codes = registry.rule_codes.get(func_name, set())
            # 生成唯一 code：优先用规则 codes 的第一个，但追加函数名避免多规则共享同一 code 冲突
            if codes:
                code = f"{sorted(codes)[0]}-{func_name}"
            else:
                code = f"PY-{func_name}"
            kind = _python_category_to_kind(category)
            cat_code = _python_category_to_unified_code(category)

            cat = None
            if cat_code:
                cat = db.query(RuleCategory).filter(RuleCategory.code == cat_code).first()

            fingerprint = hashlib.md5(f"python:{func_name}:{code}".encode()).hexdigest()[:32]

            # 幂等检查
            existing = db.query(UnifiedRule).filter(
                UnifiedRule.code == code,
                UnifiedRule.source == "python",
            ).first()

            if existing:
                if existing.source_fingerprint == fingerprint:
                    result.skipped += 1
                    continue
                existing.name = func_name
                existing.source_fingerprint = fingerprint
                existing.category_id = cat.id if cat else None
                result.skipped += 1  # 更新算跳过
            else:
                ur = UnifiedRule(
                    id=uuid.uuid4(),
                    category_id=cat.id if cat else None,
                    rule_kind=kind,
                    code=code,
                    name=func_name,
                    description=fn.__doc__,
                    severity="warning",
                    enabled=True,
                    status="active",
                    source="python",
                    engine_type="python_decorator",
                    engine_ref=f"app.services.rules.registry:{func_name}",
                    priority=0,
                    source_fingerprint=fingerprint,
                )
                db.add(ur)
                result.imported += 1

        except Exception as e:
            result.errors.append({"func_name": func_name, "error": str(e)})

    db.commit()
    return result
