"""
规则引擎入口 — 钩稽校验编排

规则实现分布在 app.services.rules.* 模块。
"""

from __future__ import annotations

import logging

from app.services.rule_models import IssueCandidate, RuleContext
from app.services.rules import legacy_engine  # noqa: F401 — 注册遗留规则
from app.services.rules import supplemental  # noqa: F401
from app.services.rules.dsl_rules import run_dsl_rules
from app.services.rules.registry import registry
from app.services.rules.legacy_engine import EXTRACTED_DATA_RULES, RULE_CATEGORIES, get_rule_summary

logger = logging.getLogger(__name__)

# 向后兼容：导出工具函数
from app.services.rules.legacy_engine import (  # noqa: E402
    _approx_eq,
    _class_label,
    _money,
    _parse_num,
    _pct,
)


def _disabled_rule_codes(ctx: RuleContext) -> set[str]:
    codes = set(ctx.disabled_rule_codes or [])
    return codes


def run_rules(ctx: RuleContext) -> list[IssueCandidate]:
    """执行所有启用的规则"""
    all_issues: list[IssueCandidate] = []

    dsl_issues = run_dsl_rules(ctx)
    all_issues.extend(dsl_issues)

    disabled = _disabled_rule_codes(ctx)
    if ctx.rule_scope:
        rules_to_run = registry.filter_rules(categories=ctx.rule_scope, disabled_codes=disabled)
    else:
        rules_to_run = registry.filter_rules(disabled_codes=disabled)

    for rule_fn in rules_to_run:
        if rule_fn in EXTRACTED_DATA_RULES and not ctx.extracted_data and not ctx.standardized_data:
            continue
        try:
            issues = rule_fn(ctx)
            all_issues.extend(issues)
        except Exception as e:
            logger.warning(f"规则 {rule_fn.__name__} 执行异常: {e}", exc_info=True)
            all_issues.append(IssueCandidate(
                rule_code="SYSTEM",
                severity="info",
                section_id="",
                title=f"规则 {rule_fn.__name__} 执行异常",
                description="规则执行异常，请联系管理员查看后端日志",
            ))
    return all_issues


def run_rules_by_category(ctx: RuleContext, categories: list[str]) -> list[IssueCandidate]:
    """执行指定类别的规则"""
    ctx_copy = ctx.model_copy(update={"rule_scope": categories})
    return run_rules(ctx_copy)


__all__ = [
    "run_rules",
    "run_rules_by_category",
    "get_rule_summary",
    "RuleContext",
    "IssueCandidate",
    "RULE_CATEGORIES",
    "EXTRACTED_DATA_RULES",
]
