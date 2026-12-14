"""
审核结果聚合器
合并数据验证轨 + 文字审核轨的结果，执行差异合并策略
"""

import uuid
from typing import Any, Dict, List, Literal
from uuid import UUID

from sqlalchemy.orm import Session

from ..models.models import AuditIssue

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


def _ensure_pipeline_sources(issues: List[Dict[str, Any]]) -> None:
    """入参来源门禁：只接受 pipeline 自有来源或 None（历史 NULL 行）。

    非 `_PIPELINE_OWNED_SOURCES` 且非 None 的入参（channel_l / manual /
    huaanwork_* 等外来来源）直接拒绝，不得再静默跳过。
    """
    for issue in issues:
        source = issue.get("issue_source")
        if source is not None and source not in _PIPELINE_OWNED_SOURCES:
            raise ValueError(
                f"persist_pipeline_issues 拒绝非 pipeline 自有来源的问题: {source!r}"
            )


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

    返回实际新增/更新的行数（`saved_count`），只累计真正落库的入参：
    非 pipeline 自有来源且非 None 的入参在任何写入前直接 `ValueError`；
    历史 NULL-source 行与 NULL-source 入参同键命中时允许原位更新，
    但仍保持 NULL 行不被 diff 消除 / replace 删除的 fail-safe 语义。
    """
    rid = report_id if isinstance(report_id, UUID) else UUID(str(report_id))
    _ensure_pipeline_sources(issues)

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
    saved_count = 0

    for issue in issues:
        key = _issue_merge_key(issue)
        new_keys.add(key)
        existing = existing_map.get(key)
        if existing is not None:
            # 键含 issue_source：命中只可能是自有来源或双方均为 NULL 的历史行，
            # 两种情况都允许原位更新（NULL 行更新后 issue_source 保持 NULL）。
            _apply_issue_updates(existing, issue)
        else:
            db.add(_audit_issue_from_dict(rid, issue))
        saved_count += 1

    # 遍历完整 existing_issues（而非 existing_map.items()），避免历史库同键重复待处理行漏网
    for existing in existing_issues:
        if (
            existing.status == "待处理"
            and in_executed_scope(existing, executed_scopes)
            and _row_merge_key(existing) not in new_keys
        ):
            existing.status = "已消除"

    db.flush()
    return saved_count
