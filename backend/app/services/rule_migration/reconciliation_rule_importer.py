"""勾稽规则导入器 —— 从 UFA Excel 勾稽规则导入到 reconciliation_rule 表 + rule_version 版本快照。

依据：
- docs/规则统一治理实施方案-策略A.md §2.6.3（UFA 勾稽映射键：rule_sheet + rule_no + formula_hash）
- backend/app/services/ufa/config/reconciliation_rules.py（Excel 加载逻辑）
- backend/app/services/ufa/reconciliation/models.py（ReconciliationRule dataclass）

幂等：相同 rule_sheet + rule_no + formula_hash 的规则不重复导入，仅更新元数据。
每次导入生成初始版本快照到 rule_version 表。
错误行收集不中断（R8 预防）。
"""
from __future__ import annotations

import hashlib
import uuid
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy.orm import Session

from app.models.models import (
    UnifiedRule, ReconciliationRule as ReconciliationRuleModel,
    RuleVersion, RuleCategory,
)


@dataclass
class ReconImportResult:
    """勾稽规则导入结果。"""
    total_rows: int = 0
    imported: int = 0
    updated: int = 0
    skipped: int = 0
    errors: list[dict[str, Any]] = field(default_factory=list)
    warnings: list[dict[str, Any]] = field(default_factory=list)
    import_batch_id: uuid.UUID | None = None
    versions_created: int = 0


def _formula_hash(formula: str) -> str:
    """公式的稳定 hash。"""
    return hashlib.md5(formula.encode("utf-8")).hexdigest()[:16]


# Known code-field keywords — comparing different code types is a semantic error.
_CODE_FIELD_KEYWORDS = ("基金主代码", "交易代码", "基金代码", "下属分级基金的交易代码")

# Time-window keywords — comparing different time windows is a semantic error.
_TIME_WINDOW_KEYWORDS = ("过去三年", "过去六个月", "过去一年", "过去五年", "成立以来")


def _validate_formula_semantics(
    formula: str,
    rule_no: str,
    rule_sheet: str,
) -> list[dict[str, Any]]:
    """非阻塞式公式语义校验：检测常见的逻辑配置错误。

    检测项：
    1. 公式左右两侧同时包含不同代码字段（如 基金主代码 vs 交易代码）
    2. 公式左右两侧包含不同的时间窗口标签（如 过去三年 vs 过去六个月）
    """
    warnings: list[dict[str, Any]] = []
    if "=" not in formula:
        return warnings

    left, right = formula.split("=", 1)
    left, right = left.strip(), right.strip()

    # Check 1: different code field types compared for equality
    left_codes = [kw for kw in _CODE_FIELD_KEYWORDS if kw in left]
    right_codes = [kw for kw in _CODE_FIELD_KEYWORDS if kw in right]
    if left_codes and right_codes:
        left_set = set(left_codes)
        right_set = set(right_codes)
        if left_set != right_set:
            warnings.append({
                "rule_no": rule_no,
                "rule_sheet": rule_sheet,
                "warning_type": "code_field_mismatch",
                "message": (
                    f"公式左侧代码字段 {left_codes} 与右侧代码字段 {right_codes} 不同，"
                    "等值比对可能产生误报"
                ),
            })

    # Check 2: different time windows
    left_windows = [kw for kw in _TIME_WINDOW_KEYWORDS if kw in left]
    right_windows = [kw for kw in _TIME_WINDOW_KEYWORDS if kw in right]
    if left_windows and right_windows:
        if set(left_windows) != set(right_windows):
            warnings.append({
                "rule_no": rule_no,
                "rule_sheet": rule_sheet,
                "warning_type": "time_window_mismatch",
                "message": (
                    f"公式左侧时间窗口 {left_windows} 与右侧时间窗口 {right_windows} 不同，"
                    "等值比对无业务意义"
                ),
            })

    return warnings


def _fingerprint(rule_sheet: str, rule_no: str, formula: str) -> str:
    """生成 source_fingerprint = rule_sheet:rule_no:formula_hash。"""
    return f"{rule_sheet}:{rule_no}:{_formula_hash(formula)}"


def _scope_to_category_code(rule_sheet: str) -> str:
    """rule_sheet → 分类树 code 映射。"""
    if rule_sheet == "跨期勾稽":
        return "一致性校验规则.跨期"
    return "一致性校验规则.文档内"  # 当期勾稽


def _scope_to_recon_scope(rule_sheet: str) -> str:
    """rule_sheet → recon_scope 映射。"""
    if rule_sheet == "跨期勾稽":
        return "cross"
    return "current"


def _make_version_snapshot(
    ur_id: uuid.UUID,
    code: str,
    name: str,
    formula: str,
    raw_formula: str,
    rule_sheet: str,
    rule_no: str,
    problem_type: str,
    severity: str,
    recon_scope: str,
    applicable_fund_types: list[str],
    excluded_fund_types: list[str],
    applicable_fund_codes: list[str],
    excluded_fund_codes: list[str],
    skip_new_fund: bool,
    remark: str,
) -> dict[str, Any]:
    """生成版本快照 JSON。"""
    return {
        "rule_id": str(ur_id),
        "code": code,
        "name": name,
        "rule_kind": "reconciliation",
        "formula": formula,
        "raw_formula": raw_formula,
        "rule_sheet": rule_sheet,
        "rule_no": rule_no,
        "problem_type": problem_type,
        "severity": severity,
        "recon_scope": recon_scope,
        "applicable_fund_types": applicable_fund_types,
        "excluded_fund_types": excluded_fund_types,
        "applicable_fund_codes": applicable_fund_codes,
        "excluded_fund_codes": excluded_fund_codes,
        "skip_new_fund": skip_new_fund,
        "remark": remark,
    }


def import_reconciliation_rules_from_ufa(
    db: Session,
    recon_rules_obj: Any,
    *,
    import_batch_id: uuid.UUID | None = None,
) -> ReconImportResult:
    """从已加载的 UFA ReconciliationRules 对象导入勾稽规则到 DB。

    Args:
        db: 数据库会话
        recon_rules_obj: UFA ReconciliationRules 实例（有 rules 属性 dict[sheet, list[ReconciliationRule]]）
        import_batch_id: 导入批次 ID

    Returns:
        ReconImportResult
    """
    batch_id = import_batch_id or uuid.uuid4()
    result = ReconImportResult(import_batch_id=batch_id)

    # 预加载分类节点
    cat_cache: dict[str, RuleCategory | None] = {}
    for sheet in ("当期勾稽", "跨期勾稽"):
        cat_code = _scope_to_category_code(sheet)
        cat_cache[cat_code] = db.query(RuleCategory).filter(RuleCategory.code == cat_code).first()

    rules_by_sheet: dict[str, list[Any]] = recon_rules_obj.rules

    for sheet_name, rules in rules_by_sheet.items():
        cat_code = _scope_to_category_code(sheet_name)
        category = cat_cache.get(cat_code)
        recon_scope = _scope_to_recon_scope(sheet_name)

        for ufa_rule in rules:
            result.total_rows += 1
            try:
                # 校验必填字段
                if not ufa_rule.formula or not str(ufa_rule.formula).strip():
                    raise ValueError("formula 为空")
                if not ufa_rule.rule_no or not str(ufa_rule.rule_no).strip():
                    raise ValueError("rule_no 为空")

                formula = str(ufa_rule.formula).strip()
                rule_no = str(ufa_rule.rule_no).strip()
                raw_formula = str(ufa_rule.raw_formula or formula)
                fingerprint = _fingerprint(sheet_name, rule_no, formula)
                code = f"RECON-{sheet_name}-{rule_no}"
                name = f"{sheet_name} #{rule_no}"

                # 语义校验（非阻塞，仅收集警告）
                sem_warnings = _validate_formula_semantics(formula, rule_no, sheet_name)
                result.warnings.extend(sem_warnings)

                applicable_fund_types = list(ufa_rule.applicable_fund_types or [])
                excluded_fund_types = list(ufa_rule.excluded_fund_types or [])
                applicable_fund_codes = list(ufa_rule.applicable_fund_codes or [])
                excluded_fund_codes = list(ufa_rule.excluded_fund_codes or [])

                # 幂等检查
                existing = db.query(UnifiedRule).filter(
                    UnifiedRule.code == code,
                    UnifiedRule.rule_kind == "reconciliation",
                ).first()

                if existing:
                    if existing.source_fingerprint == fingerprint:
                        if existing.status != "active":
                            existing.status = "active"
                            existing.enabled = True
                            result.updated += 1
                        else:
                            result.skipped += 1
                        continue
                    # 更新
                    existing.name = name
                    existing.source_fingerprint = fingerprint
                    existing.import_batch_id = batch_id
                    existing.category_id = category.id if category else None
                    existing.applicable_fund_types = applicable_fund_types or None
                    existing.excluded_fund_types = excluded_fund_types or None
                    existing.applicable_fund_codes = applicable_fund_codes or None
                    existing.excluded_fund_codes = excluded_fund_codes or None
                    existing.skip_new_fund = ufa_rule.skip_new_fund
                    existing.severity = ufa_rule.severity or "warning"

                    sub = db.query(ReconciliationRuleModel).filter(
                        ReconciliationRuleModel.rule_id == existing.id
                    ).first()
                    if sub:
                        sub.recon_scope = recon_scope
                        sub.formula = formula
                        sub.raw_formula = raw_formula
                        sub.problem_type = ufa_rule.problem_type or ""
                        sub.rule_sheet = sheet_name
                        sub.rule_no = rule_no
                        sub.remark = ufa_rule.remark or ""

                    # 生成新版本快照
                    version = RuleVersion(
                        id=uuid.uuid4(),
                        rule_id=existing.id,
                        version_no=_next_version_no(db, existing.id),
                        snapshot=_make_version_snapshot(
                            existing.id, code, name, formula, raw_formula,
                            sheet_name, rule_no, ufa_rule.problem_type or "",
                            ufa_rule.severity or "warning", recon_scope,
                            applicable_fund_types, excluded_fund_types,
                            applicable_fund_codes, excluded_fund_codes,
                            ufa_rule.skip_new_fund, ufa_rule.remark or "",
                        ),
                        change_summary=f"更新：fingerprint 变化",
                    )
                    db.add(version)
                    db.flush()  # 确保 version 持久化
                    existing.current_version_id = version.id
                    result.updated += 1
                    result.versions_created += 1
                else:
                    # 新建
                    rule_id = uuid.uuid4()
                    ur = UnifiedRule(
                        id=rule_id,
                        category_id=category.id if category else None,
                        rule_kind="reconciliation",
                        code=code,
                        name=name,
                        description=f"UFA 勾稽规则：{sheet_name} #{rule_no}",
                        severity=ufa_rule.severity or "warning",
                        enabled=True,
                        status="active",
                        source="excel_import",
                        engine_type="ufa_ast",
                        engine_ref=formula,
                        import_batch_id=batch_id,
                        priority=0,
                        source_fingerprint=fingerprint,
                        applicable_fund_types=applicable_fund_types or None,
                        excluded_fund_types=excluded_fund_types or None,
                        applicable_fund_codes=applicable_fund_codes or None,
                        excluded_fund_codes=excluded_fund_codes or None,
                        skip_new_fund=ufa_rule.skip_new_fund,
                    )
                    db.add(ur)
                    db.flush()  # 确保 ur 持久化，满足 rule_version.rule_id FK 约束

                    sub = ReconciliationRuleModel(
                        rule_id=rule_id,
                        recon_scope=recon_scope,
                        formula=formula,
                        raw_formula=raw_formula,
                        problem_type=ufa_rule.problem_type or "",
                        rule_sheet=sheet_name,
                        rule_no=rule_no,
                        remark=ufa_rule.remark or "",
                    )
                    db.add(sub)

                    # 初始版本快照
                    version = RuleVersion(
                        id=uuid.uuid4(),
                        rule_id=rule_id,
                        version_no=1,
                        snapshot=_make_version_snapshot(
                            rule_id, code, name, formula, raw_formula,
                            sheet_name, rule_no, ufa_rule.problem_type or "",
                            ufa_rule.severity or "warning", recon_scope,
                            applicable_fund_types, excluded_fund_types,
                            applicable_fund_codes, excluded_fund_codes,
                            ufa_rule.skip_new_fund, ufa_rule.remark or "",
                        ),
                        change_summary="初始导入版本",
                    )
                    db.add(version)
                    db.flush()  # 确保 version 持久化，满足 unified_rule.current_version_id FK
                    ur.current_version_id = version.id
                    result.imported += 1
                    result.versions_created += 1

            except Exception as e:
                result.errors.append({
                    "rule_sheet": sheet_name,
                    "rule_no": getattr(ufa_rule, "rule_no", "?"),
                    "error": str(e),
                })

    db.commit()
    return result


def _next_version_no(db: Session, rule_id: uuid.UUID) -> int:
    """获取规则的下一个版本号。"""
    latest = db.query(RuleVersion).filter(
        RuleVersion.rule_id == rule_id
    ).order_by(RuleVersion.version_no.desc()).first()
    return (latest.version_no + 1) if latest else 1


def import_reconciliation_rules_from_excel(
    db: Session,
    config_dir: str,
    *,
    import_batch_id: uuid.UUID | None = None,
) -> ReconImportResult:
    """从 Excel 配置目录导入勾稽规则。"""
    from pathlib import Path
    from app.services.ufa.config.reconciliation_rules import ReconciliationRules

    loader = ReconciliationRules(Path(config_dir))
    loader.load()
    return import_reconciliation_rules_from_ufa(
        db, loader, import_batch_id=import_batch_id
    )
