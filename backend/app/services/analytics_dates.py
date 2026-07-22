"""Analytics 日期分桶 — PostgreSQL / SQLite 兼容"""

from datetime import timedelta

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


def _is_workday(d) -> bool:
    """工作日判定：周一至周五（不含法定节假日，无节假日日历时按此口径）"""
    return d.weekday() < 5


def _next_workday(d):
    """起始日顺延：若落在周末则顺延到下一个工作日"""
    while not _is_workday(d):
        d = d + timedelta(days=1)
    return d


def _workdays_between(start, end) -> int:
    """[start, end] 闭区间内的工作日天数（start > end 时返回 0）"""
    if end < start:
        return 0
    days = (end - start).days + 1
    full_weeks, rem = divmod(days, 7)
    count = full_weeks * 5
    for i in range(rem):
        if _is_workday(start + timedelta(days=full_weeks * 7 + i)):
            count += 1
    return count


def _add_workdays(start, n: int):
    """返回包含 start 在内第 n 个工作日对应的日期（n >= 1）"""
    d = _next_workday(start)
    remaining = n - 1
    while remaining > 0:
        d = d + timedelta(days=1)
        if _is_workday(d):
            remaining -= 1
    return d
