"""
规则引擎入口 — UnifiedRule 批量执行（管理端 / 兼容调用）

已重构为使用 RuleExecutionDispatcher。

重要：审核流水线（audit_pipeline）已退役通道 A，不再调用本模块。
`run_rules` 仅供管理端 dry-run/test、脚本与兼容导入使用；
加载条件为 UnifiedRule(enabled=True, status=production)。
硬勾稽请走 Channel U；库校验请走 Channel B。
"""

from __future__ import annotations

import logging
import uuid

from app.models.models import UnifiedRule
from app.services.rule_models import IssueCandidate, RuleContext
from app.services.rule_execution_dispatcher import RuleExecutionDispatcher
from app.core.database import SessionLocal

logger = logging.getLogger(__name__)

# 向后兼容：导出工具函数（从 rule_utils.py 导入）
from app.services.rule_utils import (  # noqa: E402
    approx_eq as _approx_eq,
    class_label as _class_label,
    money as _money,
    parse_num as _parse_num,
    pct as _pct,
)

# 保留 RULE_CATEGORIES 空实现或者从某个地方获取，为了兼容性
RULE_CATEGORIES = []

def get_rule_summary():
    return {"total": 0, "categories": []}

def run_rules(ctx: RuleContext) -> list[IssueCandidate]:
    """执行 enabled+production 的 UnifiedRule（不参与审核流水线）。"""
    db = SessionLocal()
    try:
        # 获取要执行的统一规则
        query = db.query(UnifiedRule).filter(
            UnifiedRule.enabled == True,
            UnifiedRule.status == "production"
        )
        if ctx.rule_scope:
            query = query.filter(UnifiedRule.category_code.in_(ctx.rule_scope))
            
        disabled_codes = set(ctx.disabled_rule_codes or [])
        if disabled_codes:
            query = query.filter(UnifiedRule.code.notin_(disabled_codes))

        rules = query.all()
        
        if not rules:
            return []

        dispatcher = RuleExecutionDispatcher()
        request_id = f"pipeline-{ctx.report_id}-{uuid.uuid4().hex[:8]}"
        
        # 执行批量规则
        batch_result = dispatcher.execute_batch(
            db=db,
            rules=rules,
            ctx=ctx,
            mode="production",
            request_id=request_id
        )
        
        return batch_result.issue_candidates
        
    except Exception as e:
        logger.exception(f"执行规则引擎发生异常: {e}")
        return [IssueCandidate(
            rule_code="SYSTEM",
            severity="info",
            section_id="",
            title="规则引擎执行异常",
            description=f"执行规则期间发生异常: {e}",
        )]
    finally:
        db.close()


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
]
