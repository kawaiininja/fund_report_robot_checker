"""信披披露窗口（工作日口径）—— 从 `routers/analytics.py` 提取的共享服务。

`routers/analytics.py` 保留 `compute_disclosure_progress` 的 re-export，
每日简报（端点 #12）复用同一窗口计算，避免两处口径漂移。
"""

from datetime import datetime

from .analytics_dates import _add_workdays, _next_workday, _workdays_between

# 基金季报/半年报/年报的披露窗口（工作日）：
# Q1季报: 4月1日起15个工作日; 半年报: 7月1日起60个工作日;
# Q3季报: 10月1日起15个工作日; 年报: 1月1日起90个工作日
DISCLOSURE_WINDOWS = (
    (1, 1, 90),   # 年报
    (4, 1, 15),   # Q1季报
    (7, 1, 60),   # 半年报
    (10, 1, 15),  # Q3季报
)


def current_disclosure_window(now: datetime) -> dict | None:
    """当前所处披露窗口的明细；不在任何窗口内返回 None。

    返回 `{window_start, window_end, workdays_total, workdays_elapsed, progress_pct}`，
    日期为 ISO 字符串；起点落周末时顺延到下一个工作日。
    """
    today = now.date()
    for month, day, window_workdays in DISCLOSURE_WINDOWS:
        window_start = _next_workday(datetime(now.year, month, day).date())
        window_end = _add_workdays(window_start, window_workdays)
        if window_start <= today <= window_end:
            elapsed = _workdays_between(window_start, today)
            return {
                "window_start": window_start.isoformat(),
                "window_end": window_end.isoformat(),
                "workdays_total": window_workdays,
                "workdays_elapsed": elapsed,
                "progress_pct": min(100, round(elapsed / window_workdays * 100)),
            }
    return None


def compute_disclosure_progress(now: datetime) -> int:
    """信披窗口进度（工作日口径）：已过工作日 / 窗口工作日 × 100，不在窗口内返回 0"""
    window = current_disclosure_window(now)
    return window["progress_pct"] if window else 0
