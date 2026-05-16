from typing import List, Dict, Any
from app.services.rule_models import RuleContext, IssueCandidate
from app.services.dsl_engine import evaluate_dsl
from app.models.models import RuleConfig
from sqlalchemy.orm import Session
from app.core.database import SessionLocal
import logging

logger = logging.getLogger(__name__)

def run_dsl_rules(ctx: RuleContext) -> List[IssueCandidate]:
    """运行数据库中的 DSL 规则"""
    issues = []
    try:
        with SessionLocal() as db:
            dsl_configs = db.query(RuleConfig).filter(
                RuleConfig.enabled == True,
                RuleConfig.rule_type == "dsl"
            ).all()
            
            # 准备上下文数据
            context_data = {
                "report_info": ctx.get_report_info(),
                "sections": ctx.sections,
                "fund_type": ctx.get_fund_type(),
            }
            if ctx.standardized_data:
                context_data["financial_indicators"] = ctx.standardized_data.financial_indicators
                context_data["share_changes"] = ctx.standardized_data.share_changes
                context_data["nav_performance"] = ctx.standardized_data.nav_performance
                context_data["top10_stocks"] = ctx.standardized_data.top10_stocks

            for config in dsl_configs:
                if not config.dsl_expression:
                    continue
                
                result = evaluate_dsl(config.dsl_expression, context_data, config.thresholds)
                if result:
                    # 如果 DSL 返回 True，或者返回了字符串（作为描述），则视为触发了规则
                    desc = config.description
                    if isinstance(result, str):
                        desc = result
                    issues.append(IssueCandidate(
                        rule_code=config.rule_code,
                        severity=config.severity,
                        section_id="",  # 可以在 DSL 中返回具体 section
                        title=config.name,
                        description=desc or "触发了动态规则"
                    ))
    except Exception as e:
        logger.error(f"执行 DSL 规则异常: {e}")
        
    return issues
