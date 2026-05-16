import logging
from typing import Any, Dict, Optional
import simpleeval

logger = logging.getLogger(__name__)

def approx_eq(a: float, b: float, rel_tol: float = 0.001, abs_tol: float = 1.0) -> bool:
    """近似相等判断（相对误差+绝对误差）"""
    if a is None or b is None:
        return False
    if a == 0 and b == 0:
        return True
    return abs(a - b) <= max(abs(b) * rel_tol, abs_tol)

def _pct(value: float) -> str:
    """格式化百分比"""
    if value is None:
        return ""
    return f"{value:.2f}%"

def _money(value: float) -> str:
    """格式化金额"""
    if value is None:
        return ""
    if abs(value) >= 1e8:
        return f"{value/1e8:,.4f}亿"
    if abs(value) >= 1e4:
        return f"{value/1e4:,.4f}万"
    return f"{value:,.2f}"

def evaluate_dsl(expression: str, context: Dict[str, Any], thresholds: Optional[Dict[str, Any]] = None) -> Any:
    """
    执行 DSL 表达式
    :param expression: DSL 表达式字符串
    :param context: 数据上下文
    :param thresholds: 动态阈值字典
    :return: 表达式执行结果
    """
    names = {
        "ctx": context,
        "T": thresholds or {},
    }
    functions = {
        "approx_eq": approx_eq,
        "abs": abs,
        "min": min,
        "max": max,
        "sum": sum,
        "money": _money,
        "pct": _pct,
    }
    
    try:
        evaluator = simpleeval.SimpleEval(names=names, functions=functions)
        return evaluator.eval(expression)
    except Exception as e:
        logger.warning(f"DSL执行失败: {expression}, Error: {e}")
        return None
