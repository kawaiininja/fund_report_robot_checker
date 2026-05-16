"""报告/问题导出服务

从 reports.py 提取的 CSV 流式导出逻辑，职责单一：
- 报告列表 CSV 导出（真流式 yield_per）
"""

import csv
import io
from datetime import datetime

from ..models.models import AuditIssue, Report
from sqlalchemy.orm import joinedload, defer


def _empty_counts() -> dict:
    return {"danger": 0, "warning": 0, "info": 0, "skip": 0}


def count_issues(report_id, db) -> dict:
    """统计单份报告的问题数量（已忽略状态归入 skip，与 severity 解耦）"""
    from sqlalchemy import func as sa_func
    rows = (
        db.query(AuditIssue.severity, AuditIssue.status, sa_func.count(AuditIssue.id))
        .filter(AuditIssue.report_id == report_id)
        .group_by(AuditIssue.severity, AuditIssue.status)
        .all()
    )
    counts = _empty_counts()
    for severity, status, cnt in rows:
        if status == "已忽略":
            counts["skip"] += int(cnt)
        elif severity in counts:
            counts[severity] += int(cnt)
    return counts


def batch_count_issues(report_ids: list, db) -> dict:
    """批量统计多个报告的问题数量，避免 N+1 查询"""
    from sqlalchemy import func as sa_func
    if not report_ids:
        return {}
    rows = (
        db.query(
            AuditIssue.report_id,
            AuditIssue.severity,
            AuditIssue.status,
            sa_func.count(AuditIssue.id),
        )
        .filter(AuditIssue.report_id.in_(report_ids))
        .group_by(AuditIssue.report_id, AuditIssue.severity, AuditIssue.status)
        .all()
    )
    result: dict = {str(rid): _empty_counts() for rid in report_ids}
    for rid, severity, status, cnt in rows:
        bucket = result.setdefault(str(rid), _empty_counts())
        if status == "已忽略":
            bucket["skip"] += int(cnt)
        elif severity in bucket:
            bucket[severity] += int(cnt)
    return result


def reports_csv_stream(query, db):
    """生成报告列表 CSV 流（UTF-8 with BOM，逐行 yield 的真流式）

    内部通过 yield_per 流式遍历报告，并按批次查询问题计数，
    避免调用方预加载 ID 列表导致 OOM。
    """
    from sqlalchemy import func as sa_func

    buf = io.StringIO()
    buf.write("\ufeff")
    writer = csv.writer(buf)
    writer.writerow([
        "报告 ID", "基金代码", "基金名称", "报告类型", "报告期末",
        "版本", "状态", "严重问题", "警告", "提示", "已忽略", "创建时间",
    ])
    yield buf.getvalue().encode("utf-8")
    buf.seek(0)
    buf.truncate(0)

    # 按批次收集 report_id，每批最多 500 条查一次问题计数
    _BATCH_SIZE = 500
    batch: list = []
    batch_rows: list = []

    for r in query.yield_per(1000):
        batch.append(str(r.id))
        batch_rows.append(r)

        if len(batch) >= _BATCH_SIZE:
            counts_map = _batch_count_issues(batch, db)
            for rid, row in zip(batch, batch_rows):
                c = counts_map.get(rid, _empty_counts())
                _write_report_row(writer, buf, row, c)
                yield buf.getvalue().encode("utf-8")
                buf.seek(0)
                buf.truncate(0)
            batch.clear()
            batch_rows.clear()

    # 处理剩余不足一批的数据
    if batch:
        counts_map = _batch_count_issues(batch, db)
        for rid, row in zip(batch, batch_rows):
            c = counts_map.get(rid, _empty_counts())
            _write_report_row(writer, buf, row, c)
            yield buf.getvalue().encode("utf-8")
            buf.seek(0)
            buf.truncate(0)


def _write_report_row(writer, buf, r, c: dict):
    """写入单行报告 CSV"""
    writer.writerow([
        str(r.id),
        r.fund.code if r.fund else "",
        r.fund.name if r.fund else "",
        r.report_type,
        str(r.period_end),
        r.version,
        r.status,
        c["danger"], c["warning"], c["info"], c["skip"],
        r.created_at.isoformat() if r.created_at else "",
    ])
