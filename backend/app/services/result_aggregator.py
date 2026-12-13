"""
审核结果聚合器
合并数据验证轨 + 文字审核轨的结果，执行差异合并策略
"""

import logging
import uuid
from typing import Any, Dict, List, Literal
from uuid import UUID

from sqlalchemy.orm import Session
from sqlalchemy.exc import OperationalError

from ..models.models import AuditIssue, AuditTask

logger = logging.getLogger(__name__)

# pipeline 自有来源：仅这些来源的问题允许在 diff/replace 中被消除/删除/覆盖；
# channel_l（技能发现）、manual（人工登记）、huaanwork_*（集成回写）等外来来源永不被 pipeline 触碰。
# 注意：SQL IN (...) 不含 NULL，issue_source=NULL 的历史行同样永不消除/删除（fail-safe，force_rerun 也清不掉）
_PIPELINE_OWNED_SOURCES = ("ai_audit", "data_validator", "rule", "banned_word")


def _issue_merge_key(issue: Dict[str, Any]) -> tuple:
    # 来源隔离：issue_source 参与 merge key，同一内容在不同来源下是不同问题，永不跨来源合并/覆盖
    return (
        issue.get("issue_source"),
        issue.get("section") or "",
        issue.get("title") or "",
        issue.get("severity") or "warning",
        issue.get("description") or "",
    )


def _row_merge_key(row: AuditIssue) -> tuple:
    """ORM 行转成与 _issue_merge_key 相同字段组（含 issue_source）。"""
    return (
        row.issue_source,
        row.section or "",
        row.title or "",
        row.severity or "warning",
        row.description or "",
    )


def is_legacy_banned(row: AuditIssue) -> bool:
    """旧版禁用词行形态（Phase 1a 前 text_auditor 内嵌扫描的 ai_audit 产物）。"""
    return (
        row.issue_source == "ai_audit"
        and (row.title or "").startswith("禁用词：")
        and (row.description or "").startswith("命中禁用词「")
    )


def in_executed_scope(row: AuditIssue, scopes: dict[str, bool] | None) -> bool:
    """行是否处于本次实际执行通道的作用域内（决定 diff 是否允许消除）。

    scopes=None 表示调用方未提供执行作用域（脚本/旧调用）：沿用旧的
    全自有来源消除语义；显式 scopes 时按通道收窄，未执行的通道永不消除。
    """
    if scopes is None:
        return row.issue_source in _PIPELINE_OWNED_SOURCES
    if row.issue_source == "banned_word" or is_legacy_banned(row):
        return bool(scopes.get("banned_words"))
    if row.issue_source == "ai_audit":
        return bool(scopes.get("c"))
    if row.issue_source == "data_validator":
        # 延迟导入：channel_u_service 顶层会加载 fund_extractor，避免聚合器导入即付出该开销
        from app.services.channel_u_service import _CHANNEL_U_TITLE_MARKERS

        is_u = any(marker in (row.title or "") for marker in _CHANNEL_U_TITLE_MARKERS)
        return bool(scopes.get("u") if is_u else scopes.get("b"))
    return False


def _audit_issue_from_dict(report_id: UUID, issue: Dict[str, Any]) -> AuditIssue:
    return AuditIssue(
        report_id=report_id,
        severity=issue.get("severity", "warning"),
        section=issue.get("section", ""),
        section_title=issue.get("section_title"),
        title=issue.get("title", ""),
        description=issue.get("description", ""),
        rule_id=issue.get("rule_id"),
        highlight_pos=issue.get("highlight_pos"),
        diff_value=issue.get("diff_value") or "",
        ai_suggestion=issue.get("ai_suggestion"),
        status="待处理",
        issue_source=issue.get("issue_source"),
        element_type=issue.get("element_type"),
    )


def _apply_issue_updates(existing: AuditIssue, issue: Dict[str, Any]) -> None:
    existing.severity = issue.get("severity", existing.severity)
    existing.section = issue.get("section", existing.section)
    existing.section_title = issue.get("section_title", existing.section_title)
    existing.title = issue.get("title", existing.title)
    existing.description = issue.get("description", existing.description)
    existing.rule_id = issue.get("rule_id", existing.rule_id)
    existing.highlight_pos = issue.get("highlight_pos", existing.highlight_pos)
    existing.diff_value = issue.get("diff_value") or existing.diff_value or ""
    existing.ai_suggestion = issue.get("ai_suggestion", existing.ai_suggestion)
    existing.issue_source = issue.get("issue_source", existing.issue_source)
    existing.element_type = issue.get("element_type", existing.element_type)


def persist_pipeline_issues(
    db: Session,
    report_id: str | uuid.UUID,
    issues: List[Dict[str, Any]],
    *,
    mode: Literal["diff", "replace"] = "diff",
    executed_scopes: dict[str, bool] | None = None,
) -> int:
    """将 pipeline 检出问题写入 AuditIssue；flush 但不 commit。

    diff 按带 issue_source 的 merge key 合并、按本次实际执行作用域（executed_scopes）
    收窄消除范围；executed_scopes=None 时保持旧的全自有来源消除语义。
    replace 物理删除全部自有来源行后重建（端点侧仅限 rule_admin 触发）。
    """
    rid = report_id if isinstance(report_id, UUID) else UUID(str(report_id))

    if mode == "replace":
        db.query(AuditIssue).filter(
            AuditIssue.report_id == rid,
            AuditIssue.issue_source.in_(_PIPELINE_OWNED_SOURCES),
        ).delete()
        for issue in issues:
            db.add(_audit_issue_from_dict(rid, issue))
        db.flush()
        return len(issues)

    existing_issues = db.query(AuditIssue).filter(AuditIssue.report_id == rid).all()
    existing_map = {_row_merge_key(i): i for i in existing_issues}
    new_keys: set[tuple] = set()
    skipped_foreign = 0

    for issue in issues:
        key = _issue_merge_key(issue)
        new_keys.add(key)
        if key in existing_map:
            existing = existing_map[key]
            if existing.issue_source not in _PIPELINE_OWNED_SOURCES:
                # merge key 命中外来来源行：整行跳过，不覆盖 issue_source / highlight_pos 等溯源信息
                skipped_foreign += 1
                continue
            _apply_issue_updates(existing, issue)
        else:
            db.add(_audit_issue_from_dict(rid, issue))

    # 遍历完整 existing_issues（而非 existing_map.items()），避免历史库同键重复待处理行漏网
    for existing in existing_issues:
        if (
            existing.status == "待处理"
            and in_executed_scope(existing, executed_scopes)
            and _row_merge_key(existing) not in new_keys
        ):
            existing.status = "已消除"

    if skipped_foreign:
        logger.info(
            "persist_pipeline_issues report_id=%s skipped_foreign=%d（merge key 命中外来来源行，已跳过）",
            rid, skipped_foreign,
        )
    db.flush()
    return len(issues)


def merge_issues_to_task(
    task_id: str,
    issues: List[Dict[str, Any]],
    db: Session,
    issue_source: str = "data_validator",
    element_type: str = "mixed",
) -> Dict[str, Any]:
    """
    将问题列表合并写入 AuditIssue 表，关联到 AuditTask。
    差异合并策略：保留已处理问题状态，仅更新/新增/标记消除。
    默认 issue_source=data_validator（通道 A 退役后新写入不再默认标 rule）。
    """
    try:
        uid = UUID(task_id)
    except ValueError:
        return {"issues_created": 0, "issues": [], "status": "error", "message": "无效的任务ID"}

    task = db.query(AuditTask).filter(AuditTask.id == uid).first()
    if not task:
        return {"issues_created": 0, "issues": [], "status": "error", "message": "审核任务不存在"}

    created: List[Dict[str, Any]] = []
    try:
        # 乐观锁（PostgreSQL 支持，SQLite 静默忽略）
        try:
            db.query(AuditTask).filter(AuditTask.id == uid).with_for_update().one()
        except OperationalError:
            pass

        existing_issues = db.query(AuditIssue).filter(AuditIssue.task_id == uid).all()
        existing_map = {
            (i.section or "", i.title, i.severity, i.description or ""): i for i in existing_issues
        }
        new_keys = set()
        skipped_foreign = 0

        for issue in issues:
            desc = issue.get("description", "")
            key = (
                issue.get("section", ""),
                issue.get("title", ""),
                issue.get("severity", "warning"),
                desc,
            )
            new_keys.add(key)
            if key in existing_map:
                existing = existing_map[key]
                if existing.issue_source not in _PIPELINE_OWNED_SOURCES:
                    # 外来来源（channel_l / manual 等）行：整行跳过，不覆盖溯源信息
                    skipped_foreign += 1
                    continue
                existing.description = issue.get("description", "")
                existing.highlight_pos = issue.get("highlight_pos")
                existing.issue_source = issue_source
                existing.element_type = element_type
            else:
                ai = AuditIssue(
                    report_id=task.source_id,  # 向下兼容现有 report_id
                    task_id=uid,
                    severity=issue.get("severity", "warning"),
                    section=issue.get("section", ""),
                    title=issue.get("title", ""),
                    description=issue.get("description", ""),
                    highlight_pos=issue.get("highlight_pos"),
                    status="待处理",
                    issue_source=issue_source,
                    element_type=element_type,
                )
                db.add(ai)
            created.append({
                "severity": issue.get("severity", "warning"),
                "section": issue.get("section", ""),
                "title": issue.get("title", ""),
            })

        # 对本次未检出但之前存在的问题，标记为"已消除"（仅 pipeline 自有来源）
        for key, existing in existing_map.items():
            if (
                key not in new_keys
                and existing.status == "待处理"
                and existing.issue_source in _PIPELINE_OWNED_SOURCES
            ):
                existing.status = "已消除"

        task.status = "审核中" if issues else "已完成"
        task.audit_summary = {
            "total_issues": len(created),
            "by_severity": {
                "danger": len([i for i in issues if i.get("severity") == "danger"]),
                "warning": len([i for i in issues if i.get("severity") == "warning"]),
                "info": len([i for i in issues if i.get("severity") == "info"]),
            },
        }
        db.commit()
    except Exception:
        db.rollback()
        logger.exception("审核结果聚合失败 task_id=%s", task_id)
        raise

    return {
        "issues_created": len(created),
        "issues": created,
        "skipped_foreign": skipped_foreign,
        "status": "completed",
    }
