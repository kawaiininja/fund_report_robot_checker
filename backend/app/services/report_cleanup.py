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
    UFAExtractionRun,
    UFAReconciliationRun,
    UFAReconciliationResult,
    UFAFieldValue,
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


def delete_single_report(
    db: Session,
    report_id: str,
    current_user: User,
    ip_address: str | None = None,
) -> dict:
    """删除单个报告及其关联的全部审核数据。

    删除范围：
      - 关联的 AuditIssue（审核问题）
      - 关联的 UFA 提取/勾稽数据（UFAFieldValue, UFAReconciliationResult,
        UFAReconciliationRun, UFAExtractionRun）
      - 关联的 Extracted* 提取表
      - 关联的 AuditSession + RobotChatMessage
      - 关联的 AuditTask
      - Report 记录本身

    注意：不删除物理上传文件，仅清理数据库记录。
    """
    from uuid import UUID as _UUID

    try:
        rid = _UUID(report_id)
    except (ValueError, AttributeError):
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})

    report = db.query(Report).filter(Report.id == rid).first()
    if not report:
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})

    report_title = f"{report.fund.code if report.fund else ''} {report.fund.name if report.fund else ''}"
    logger.info("开始删除报告: %s (id=%s)", report_title, report_id)

    try:
        # 1. 删除审核问题
        deleted_issues = db.query(AuditIssue).filter(
            AuditIssue.report_id == rid,
        ).delete(synchronize_session=False)

        # 2. 删除 UFA 数据（按外键依赖顺序）
        extract_runs = db.query(UFAExtractionRun).filter(
            UFAExtractionRun.report_id == rid,
        ).all()
        extract_run_ids = [run.id for run in extract_runs]

        if extract_run_ids:
            recon_runs = db.query(UFAReconciliationRun).filter(
                UFAReconciliationRun.extract_run_id.in_(extract_run_ids),
            ).all()
            recon_run_ids = [r.id for r in recon_runs]

            if recon_run_ids:
                db.query(UFAReconciliationResult).filter(
                    UFAReconciliationResult.run_id.in_(recon_run_ids),
                ).delete(synchronize_session=False)

            db.query(UFAReconciliationRun).filter(
                UFAReconciliationRun.extract_run_id.in_(extract_run_ids),
            ).delete(synchronize_session=False)

            db.query(UFAFieldValue).filter(
                UFAFieldValue.run_id.in_(extract_run_ids),
            ).delete(synchronize_session=False)

        db.query(UFAExtractionRun).filter(
            UFAExtractionRun.report_id == rid,
        ).delete(synchronize_session=False)

        # 3. 删除提取的结构化数据
        db.query(ExtractedBasicInfo).filter(
            ExtractedBasicInfo.report_id == rid,
        ).delete(synchronize_session=False)
        db.query(ExtractedFinancialIndicator).filter(
            ExtractedFinancialIndicator.report_id == rid,
        ).delete(synchronize_session=False)
        db.query(ExtractedNavPerformance).filter(
            ExtractedNavPerformance.report_id == rid,
        ).delete(synchronize_session=False)
        db.query(ExtractedPortfolio).filter(
            ExtractedPortfolio.report_id == rid,
        ).delete(synchronize_session=False)
        db.query(ExtractedShareChange).filter(
            ExtractedShareChange.report_id == rid,
        ).delete(synchronize_session=False)

        # 4. 删除审核会话及聊天记录
        sessions = db.query(AuditSession).filter(
            AuditSession.report_id == rid,
        ).all()
        session_ids = [s.id for s in sessions]
        if session_ids:
            db.query(RobotChatMessage).filter(
                RobotChatMessage.session_id.in_(session_ids),
            ).delete(synchronize_session=False)
        db.query(AuditSession).filter(
            AuditSession.report_id == rid,
        ).delete(synchronize_session=False)

        # 5. 删除审核任务（AuditTask 用 source_id + task_type='report' 关联报告）
        db.query(AuditTask).filter(
            AuditTask.source_id == rid,
            AuditTask.task_type == "report",
        ).delete(synchronize_session=False)

        # 6. 解除该报告作为 parent_version 的引用（避免 FK 约束）
        db.query(Report).filter(Report.parent_version_id == rid).update(
            {"parent_version_id": None}, synchronize_session=False,
        )

        # 7. 删除报告记录
        db.query(Report).filter(Report.id == rid).delete(synchronize_session=False)

        log_action(
            db,
            user_id=current_user.id,
            action="delete_report",
            target_type="report",
            target_id=report_id,
            new_value={"description": f"删除报告: {report_title}", "issues_deleted": deleted_issues},
            ip_address=ip_address,
        )

        db.commit()

        logger.info(
            "报告删除成功: %s, issues=%d",
            report_title, deleted_issues,
        )

        return {
            "success": True,
            "message": f"已删除报告「{report_title}」",
            "deleted": {
                "report_id": report_id,
                "issues": deleted_issues,
            },
        }
    except Exception as e:
        db.rollback()
        logger.error("删除报告失败 %s: %s", report_id, e, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"code": "DELETE_REPORT_FAILED", "message": f"删除报告失败：{e}"},
        ) from e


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
