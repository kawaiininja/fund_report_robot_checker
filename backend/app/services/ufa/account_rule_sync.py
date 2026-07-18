"""账务规则行变更 → 账务数据勾稽公式片段同步。"""

from sqlalchemy.orm import Session


def sync_accounting_formulas(db: Session, old_row: dict, new_row: dict) -> int:
    """占位实现，Task 5 填实。"""
    return 0
