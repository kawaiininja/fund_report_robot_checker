"""规则变更联动：公式校验 + 保存后热更新。

- validate_recon_formula: 保存规则前的语法/语义校验（复用 fund_extractor 引擎）
- notify_rules_changed: 行级 CRUD 后递增全局修订号并触发进程内规则热重载，
  保证"保存即生效"；热重载失败不影响保存本身（记日志，依赖修订号让 worker 后续刷新）。
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy.orm import Session

from .fund_extractor_bridge import ensure_fund_extractor_path

ensure_fund_extractor_path()

from fund_extractor.reconciliation.formula_parser import (  # noqa: E402
    FormulaParseError,
    FormulaParser,
)
from fund_extractor.reconciliation.formula_semantics import (  # noqa: E402
    validate_formula_semantics,
)

logger = logging.getLogger(__name__)

_parser = FormulaParser()


def validate_recon_formula(
    formula: str,
    rule_no: str = "",
    rule_sheet: str = "",
) -> dict:
    """校验勾稽公式：语法错误判 invalid；语义问题作为 warnings 返回不阻断。"""
    text = (formula or "").strip()
    if not text:
        return {"valid": False, "error": "公式为空", "warnings": []}
    try:
        _parser.parse(text)
    except FormulaParseError as exc:
        return {"valid": False, "error": str(exc), "warnings": []}
    warnings = validate_formula_semantics(text, rule_no=rule_no, rule_sheet=rule_sheet)
    return {"valid": True, "error": None, "warnings": warnings}


def notify_rules_changed(
    db: Session,
    changed_by: uuid.UUID | None,
    reason: str,
) -> dict:
    """规则数据变更后调用：递增修订号 + 尽力热重载进程内规则缓存。"""
    from ..rule_version_service import _increment_ruleset_revision

    revision = _increment_ruleset_revision(db, changed_by, reason)

    reloaded = False
    try:
        from .rules_manager import get_ufa_rules_manager

        result = get_ufa_rules_manager().reload()
        reloaded = bool(result and result.get("success"))
        if not reloaded:
            logger.warning("[UFA Rules] 变更后热重载未完全成功: %s", reason)
    except Exception:
        logger.warning("[UFA Rules] 变更后热重载失败: %s", reason, exc_info=True)

    return {"revision": revision, "reloaded": reloaded}
