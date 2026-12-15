"""报告数据批量清理服务。"""

import logging

from fastapi import HTTPException
from sqlalchemy import or_
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from ..models.models import (
    Report,
    AuditIssue,
    AuditSession,
    AuditSkillRun,
    AuditTask,
    IntegrationUploadIdempotency,
    RobotChatMessage,
    ExtractedBasicInfo,
    ExtractedFinancialIndicator,
    ExtractedNavPerformance,
    ExtractedPortfolio,
    ExtractedShareChange,
    RuleExecutionLog,
    UFAExtractionRun,
    UFAReconciliationRun,
    UFAReconciliationResult,
    UFAFieldValue,
    User,
)
from . import integration_idempotency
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

    # 删任何子表之前先 try 报告级租约：在途流水线持锁时立即 409，绝不阻塞等待
    # （同步删除 + 无 lock_timeout 会冻结单 worker 事件循环）。
    lease = integration_idempotency.try_acquire_report_lease(
        str(rid), bind=db.get_bind(),
    )
    if lease is None:
        raise integration_idempotency.report_busy_error()

    try:
        # 0. 解除规则执行日志的外键引用（rule_execution_log 的 report_id /
        #    issue_id / task_id 在 PG 均为 NO ACTION 约束，不解除会挡住
        #    后续 issue/task/report 删除；置 NULL 保留治理日志本身）
        _issue_ids = db.query(AuditIssue.id).filter(AuditIssue.report_id == rid)
        _task_ids = db.query(AuditTask.id).filter(
            AuditTask.source_id == rid, AuditTask.task_type == "report"
        )
        db.query(RuleExecutionLog).filter(
            or_(
                RuleExecutionLog.report_id == rid,
                RuleExecutionLog.issue_id.in_(_issue_ids),
                RuleExecutionLog.task_id.in_(_task_ids),
            )
        ).update(
            {"report_id": None, "issue_id": None, "task_id": None},
            synchronize_session=False,
        )

        # 1. 删除审核问题
        deleted_issues = db.query(AuditIssue).filter(
            AuditIssue.report_id == rid,
        ).delete(synchronize_session=False)

        # 1.5 删除 Channel L 技能运行台账（audit_skill_run.report_id 为
        #     NO ACTION 约束；问题的 skill_run_id 引用已随步骤 1 删除）
        db.query(AuditSkillRun).filter(
            AuditSkillRun.report_id == rid,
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

        # 3.5 删除集成上传幂等行（integration_upload_idempotency 对 report /
        #     audit_session 均为 NO ACTION 约束，必须早于第 4 步删 AuditSession）。
        #     先 FOR UPDATE NOWAIT 探锁：在途单飞持同一行锁时立即 409，绝不等待。
        try:
            db.query(IntegrationUploadIdempotency).filter(
                IntegrationUploadIdempotency.report_id == rid,
            ).with_for_update(nowait=True).all()
        except OperationalError as exc:
            if integration_idempotency._lock_not_available(exc):
                raise integration_idempotency.report_busy_error() from exc
            raise
        db.query(IntegrationUploadIdempotency).filter(
            IntegrationUploadIdempotency.report_id == rid,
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

        # 7. 删除报告记录（默认同步策略会把身份映射中的实例标记为已删除，
        #    调用方在 commit 后读取 report.id 时不会触发 ObjectDeletedError）
        db.query(Report).filter(Report.id == rid).delete()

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
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        logger.error("删除报告失败 %s: %s", report_id, e, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"code": "DELETE_REPORT_FAILED", "message": f"删除报告失败：{e}"},
        ) from e
    finally:
        lease.release()


def clear_all_reports_and_issues(
    db: Session,
    current_user: User,
    ip_address: str | None = None,
) -> dict:
    """在单个事务中原子性删除报告中心与审核工作台全部数据。"""
    # 删任何表之前以单连接批量 try 报告租约 + 幂等行 FOR UPDATE NOWAIT：
    # 任一报告在途 → 立即 409 REPORT_BUSY，一行都不删（防单 worker 自死锁）。
    report_ids = [row[0] for row in db.query(Report.id).order_by(Report.id).all()]
    leases, busy_rid = integration_idempotency.try_acquire_report_leases(
        report_ids, bind=db.get_bind(),
    )
    if leases is None:
        raise integration_idempotency.report_busy_error(
            f"报告 {busy_rid} 正在执行提取或审核，请稍后再试"
        )
    try:
        idem_rids = [
            row[0]
            for row in db.query(IntegrationUploadIdempotency.report_id)
            .order_by(IntegrationUploadIdempotency.report_id)
            .all()
        ]
        for idem_rid in idem_rids:
            try:
                db.query(IntegrationUploadIdempotency).filter(
                    IntegrationUploadIdempotency.report_id == idem_rid,
                ).with_for_update(nowait=True).all()
            except OperationalError as exc:
                if integration_idempotency._lock_not_available(exc):
                    raise integration_idempotency.report_busy_error(
                        f"报告 {idem_rid} 正在执行提取或审核，请稍后再试"
                    ) from exc
                raise

        session_ids = [str(s.id) for s in db.query(AuditSession.id).all()]
        file_urls = [r.file_url for r in db.query(Report.file_url).all() if r.file_url]
        task_file_urls = [t.file_url for t in db.query(AuditTask.file_url).all() if t.file_url]

        if session_ids:
            db.query(RobotChatMessage).filter(
                RobotChatMessage.session_id.in_(session_ids)
            ).delete(synchronize_session=False)

        # 解除规则执行日志的全部报告/问题/任务外键引用（NO ACTION 约束，
        # 否则挡住下方 AuditIssue/AuditTask/Report 清空）；置 NULL 保留日志
        db.query(RuleExecutionLog).update(
            {"report_id": None, "issue_id": None, "task_id": None},
            synchronize_session=False,
        )

        db.query(AuditIssue).delete(synchronize_session=False)
        db.query(AuditSkillRun).delete(synchronize_session=False)  # Channel L 台账，NO ACTION 约束
        # 幂等行对 audit_session / report 为 NO ACTION 约束，必须先清空再删会话；
        # 再次 NOWAIT 防止探测后新插入并加锁的并发上传阻塞 DELETE。
        try:
            db.query(IntegrationUploadIdempotency).with_for_update(nowait=True).all()
        except OperationalError as exc:
            if integration_idempotency._lock_not_available(exc):
                raise integration_idempotency.report_busy_error() from exc
            raise
        db.query(IntegrationUploadIdempotency).delete(synchronize_session=False)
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
    except HTTPException:
        db.rollback()
        raise
    except Exception as e:
        db.rollback()
        logger.error("清空数据失败: %s", e, exc_info=True)
        raise HTTPException(
            status_code=500,
            detail={"code": "CLEAR_ALL_FAILED", "message": f"清空数据失败：{e}"},
        ) from e
    finally:
        leases.release()
