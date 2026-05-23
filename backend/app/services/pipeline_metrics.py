"""批量处理流水线各阶段进度统计"""

from __future__ import annotations

from sqlalchemy.orm import Session

from ..models.models import Report, ScanLog
from .scanner import FolderScanner, get_scanner


def _stage_status(pct: int, *, is_last_current: bool = False) -> str:
    if pct >= 100:
        return "completed"
    if pct > 0 or is_last_current:
        return "current"
    return "pending"


def _pick_current(stages: list[dict]) -> None:
    """将第一个未完成的阶段标为 current（若尚未有 current）。"""
    if any(s["status"] == "current" for s in stages):
        return
    for stage in stages:
        if stage["pct"] < 100:
            stage["status"] = "current"
            return


def compute_batch_pipeline(db: Session) -> dict:
    scanner = get_scanner()
    watch_count = scanner.count_watch_files() if scanner else 0
    target_count = scanner.count_target_files() if scanner else 0
    sorted_count = scanner.count_sorted_files() if scanner else 0

    file_total = watch_count + target_count
    read_done = target_count
    read_pct = round(read_done / file_total * 100) if file_total else 0

    sort_done = sorted_count
    sort_pct = round(sort_done / file_total * 100) if file_total else (100 if target_count else 0)

    report_total = db.query(Report).count()
    extracting = db.query(Report).filter(Report.status == "待提取").count()
    extract_done = db.query(Report).filter(Report.status.notin_(["待提取"])).count()
    extract_pct = round(extract_done / report_total * 100) if report_total else 0

    auditing = db.query(Report).filter(Report.status == "审核中").count()
    audit_done = db.query(Report).filter(
        Report.status.in_(["待复核", "已完成", "审核完成"])
    ).count()
    audit_pct = round(audit_done / report_total * 100) if report_total else 0

    pending_review = db.query(Report).filter(Report.status == "待复核").count()
    review_done = db.query(Report).filter(
        Report.status.in_(["已完成", "审核完成"])
    ).count()
    review_pct = round(review_done / report_total * 100) if report_total else 0

    stages = [
        {
            "name": "file_read",
            "label": "文件读取",
            "total": file_total,
            "done": read_done,
            "pct": read_pct,
            "status": _stage_status(read_pct),
            "sub": f"监控 {watch_count} · 目标 {target_count}",
        },
        {
            "name": "file_sort",
            "label": "文件分拣",
            "total": file_total or target_count,
            "done": sort_done,
            "pct": sort_pct,
            "status": _stage_status(sort_pct),
            "sub": "按基金类型子文件夹归类",
        },
        {
            "name": "info_extract",
            "label": "信息提取",
            "total": report_total,
            "done": extract_done,
            "pct": extract_pct,
            "status": _stage_status(extract_pct),
            "sub": f"待提取 {extracting} 份",
        },
        {
            "name": "robot_audit",
            "label": "审文审核",
            "total": report_total,
            "done": audit_done,
            "pct": audit_pct,
            "status": _stage_status(audit_pct),
            "sub": f"审核中 {auditing} 份",
        },
        {
            "name": "result_review",
            "label": "结果复核",
            "total": report_total,
            "done": review_done,
            "pct": review_pct,
            "status": _stage_status(review_pct),
            "sub": f"待复核 {pending_review} 份",
        },
    ]
    _pick_current(stages)

    sorted_logs = db.query(ScanLog).filter(ScanLog.status.in_(["sorted", "processing", "completed"])).count()

    return {
        "file_transfer": {
            "watch_count": watch_count,
            "target_count": target_count,
            "sorted_count": sorted_count,
            "progress": read_pct / 100.0,
        },
        "stages": stages,
        "overview": {
            "today_batches": report_total,
            "processing": auditing + extracting,
            "completed": review_done,
            "paused": pending_review,
            "sorted_files": sorted_logs,
        },
    }
