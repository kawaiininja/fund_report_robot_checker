"""报告数据批量清理服务。"""

import logging

from fastapi import HTTPException
from sqlalchemy.orm import Session

from ..models.models import (
    Report,
    AuditIssue,
    AuditSession,
    AuditTask,
    RobotChatMessage,
    ExtractedBasicInfo,
    ExtractedFinancialIndicator,
    ExtractedNavPerformance,
    ExtractedPortfolio,
    ExtractedShareChange,
    User,
)
from .audit_logger import log_action

logger = logging.getLogger(__name__)


def clear_redis_task_cache() -> None:
    """清理 Redis 中 audit:task:* 的任务进度缓存。"""
    try:
        from ..core.redis_client import get_redis

        r = get_redis()
        keys = r.keys("audit:task:*")
        if keys:
            r.delete(*keys)
            logger.info("已清理 %d 个 Redis 任务缓存", len(keys))
    except Exception as e:
        logger.warning("清理 Redis 缓存失败（不影响数据一致性）: %s", e)


def delete_upload_files(file_urls: list[str]) -> None:
    """删除上传目录中的物理文件（best-effort）。"""
    from ..core.file_safety import safe_resolve_upload_path

    deleted = 0
    for url in file_urls:
        try:
            path = safe_resolve_upload_path(url)
            if path.exists():
                path.unlink()
                deleted += 1
        except Exception:
            pass
    if deleted > 0:
        logger.info("已删除 %d 个上传文件", deleted)


def clear_all_reports_and_issues(
    db: Session,
    current_user: User,
    ip_address: str | None = None,
) -> dict:
    """在单个事务中原子性删除报告中心与审核工作台全部数据。"""
    try:
        session_ids = [str(s.id) for s in db.query(AuditSession.id).all()]
        file_urls = [r.file_url for r in db.query(Report.file_url).all() if r.file_url]
        task_file_urls = [t.file_url for t in db.query(AuditTask.file_url).all() if t.file_url]

        if session_ids:
            db.query(RobotChatMessage).filter(
                RobotChatMessage.session_id.in_(session_ids)
            ).delete(synchronize_session=False)

        db.query(AuditIssue).delete(synchronize_session=False)
        db.query(AuditSession).delete(synchronize_session=False)
        db.query(ExtractedBasicInfo).delete(synchronize_session=False)
        db.query(ExtractedFinancialIndicator).delete(synchronize_session=False)
        db.query(ExtractedNavPerformance).delete(synchronize_session=False)
        db.query(ExtractedPortfolio).delete(synchronize_session=False)
        db.query(ExtractedShareChange).delete(synchronize_session=False)
        db.query(AuditTask).delete(synchronize_session=False)

        db.query(Report).filter(Report.parent_version_id.isnot(None)).update(
            {"parent_version_id": None}, synchronize_session=False
        )
        db.query(Report).delete(synchronize_session=False)

        log_action(
            db,
            user_id=current_user.id,
            action="clear_all_data",
            target_type="system",
            target_id="all",
            new_value={"description": "清空报告中心和审核工作台全部数据"},
            ip_address=ip_address,
        )

        db.commit()
        clear_redis_task_cache()
        delete_upload_files(file_urls + task_file_urls)

        return {
            "success": True,
            "message": "已清空报告中心和审核工作台全部数据",
            "deleted": {
                "sessions": len(session_ids),
                "file_urls_cleaned": len(file_urls) + len(task_file_urls),
            },
        }
    except Exception as e:
        db.rollback()
        logger.error("清空数据失败: %s", e, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"code": "CLEAR_ALL_FAILED", "message": f"清空数据失败：{e}"},
        ) from e
