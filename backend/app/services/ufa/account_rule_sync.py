"""账务规则行变更 → 账务数据勾稽公式片段同步。

移植自源 app_web_v4.py:_build_acct_rule_key_mapping (:4248) + api_save_acct_rule (:5195)
的联动语义：表格名/列名变化时，把旧片段替换为新片段，保持勾稽公式与提取 key 一致。
源侧是整表对比，目标侧 CRUD 为行级，故映射在行级新旧值上构建，语义等价。
"""

import logging

from sqlalchemy.orm import Session

from app.models.models import ReconAccountingDataRule

logger = logging.getLogger(__name__)


def build_key_mapping(old_row: dict, new_row: dict) -> dict[str, str]:
    """对比单条规则行新旧数据，生成 key 片段映射（表格名 + 列名）。"""
    mapping: dict[str, str] = {}
    old_tn = (old_row.get("table_name") or "").strip()
    new_tn = (new_row.get("table_name") or "").strip()
    if old_tn and new_tn and old_tn != new_tn:
        mapping[old_tn] = new_tn
    old_cols = old_row.get("col_names") or []
    new_cols = new_row.get("col_names") or []
    for old_cn, new_cn in zip(old_cols, new_cols):
        old_cn = (old_cn or "").strip()
        new_cn = (new_cn or "").strip()
        if old_cn and new_cn and old_cn != new_cn:
            mapping[old_cn] = new_cn
    return mapping


def sync_accounting_formulas(db: Session, old_row: dict, new_row: dict) -> int:
    """把映射应用到全部账务数据勾稽规则公式，返回被修改的规则条数。"""
    mapping = build_key_mapping(old_row, new_row)
    if not mapping:
        return 0
    count = 0
    rules = db.query(ReconAccountingDataRule).all()
    for rule in rules:
        new_formula = rule.formula
        for old, new in mapping.items():
            # 与源程序 api_save_acct_rule 行为一致：朴素子串替换，短名称可能误伤包含它的其他标识符（已知脆弱性，保持源语义）
            new_formula = new_formula.replace(old, new)
        if new_formula != rule.formula:
            rule.formula = new_formula
            count += 1
    if count:
        db.commit()
        logger.info("[account-rule-sync] 同步更新 %d 条账务勾稽公式, mapping=%s", count, mapping)
    return count
