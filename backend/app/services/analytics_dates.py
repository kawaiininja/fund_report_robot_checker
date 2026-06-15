"""Analytics 日期分桶 — PostgreSQL / SQLite 兼容"""

from sqlalchemy import func
from sqlalchemy.orm import Session


def dialect_name(db: Session) -> str:
    return db.get_bind().dialect.name


def day_bucket(column, dialect: str):
    """按日聚合：PostgreSQL 用 date_trunc，SQLite 用 strftime"""
    if dialect == "postgresql":
        return func.date_trunc("day", column)
    return func.strftime("%Y-%m-%d", column)


def format_day_key(day_val) -> str:
    """统一 day 键为 YYYY-MM-DD"""
    return str(day_val)[:10]
