"""外部问题回写引擎（Phase 1a Task 7）。

契约（规格 §3.4 + 计划 §1.3）：
- Redis 互斥锁 ``lock:integration:ext_issues:{report_id}:{issue_source}``
  （TTL 30s，compare-token-and-delete 释放）；Redis 不可用时降级为
  PostgreSQL ``Report`` 行锁（SQLite 测试环境跳过行锁）。
- 逐条 Quote Gate 校验（``validate_external_issue_quote``），七类拒绝
  全部进入 ``rejected[]`` 且不落库。
- Per-source Scoped Diff：命中「已消除」行原位复活为「待处理」（不经
  用户状态机），人工处置状态行（``HUMAN_PRESERVED_STATUSES`` 及历史
  ``"已处理"``）保持不变，仅对待处理旧行做原子条件消除。
- 事务边界（FR-M17a，锁定）：写入/更新 + flush → ``log_action`` → commit 全部
  在同一 Redis 锁内完成（无参数可选、无调用方提前放锁的路径）；异常 rollback；
  Redis 锁在 ``finally`` 中释放。
"""

from __future__ import annotations

import hashlib
import logging
import uuid

from sqlalchemy.orm import Session

from ..core.redis_client import get_redis
from ..models.models import AuditIssue, Report
from ..routers.issues import VALID_STATUSES
from ..schemas.integration import ExternalIssuesWriteRequest, ExternalIssuesWriteResult
from .audit_logger import log_action
from .integration_urls import build_workbench_url
from .text_quote_gate import (
    QUOTE_MIN_CHARS,
    extract_quote,
    normalize_quote_text,
    validate_external_issue_quote,
)

logger = logging.getLogger(__name__)

_LOCK_TTL_SECONDS = 30
_LOCK_RELEASE_LUA = (
    "if redis.call('get', KEYS[1]) == ARGV[1] then "
    "return redis.call('del', KEYS[1]) "
    "end "
    "return 0"
)

_SEVERITIES = frozenset({"danger", "warning", "info"})

_REJECT_MESSAGES = {
    "section_not_found": "section_id 未命中报告章节",
    "quote_too_short": f"quote 规范化后不足 {QUOTE_MIN_CHARS} 字符",
    "dropped_quote_mismatch": "quote 不是章节原文的连续子串",
    "original_missing": "huaanwork_typo 必须提供 original",
    "original_not_in_quote": "original 必须是 quote 的子串",
    "payload_too_large": "单条问题序列化后超过 24,576 字节上限",
}


class ConcurrentWriteError(Exception):
    """同一报告与来源已有回写持锁；集成端点映射为 409 CONCURRENT_WRITE。"""


# 单源引用 routers/issues.py 的 VALID_STATUSES；绝不导入
# validate_status_transition —— 系统复活直写数据库状态，不走用户状态机。
HUMAN_PRESERVED_STATUSES = frozenset(VALID_STATUSES).difference({"待处理", "已消除"})


def compute_external_dedupe_key(section_id, quote, title, external_key=None):
    """外部问题稳定去重键：优先去空白后的 external_key，否则 sha1 前 16 位。"""
    cleaned = external_key.strip() if isinstance(external_key, str) else ""
    if cleaned:
        return cleaned
    raw = f"{section_id}|{normalize_quote_text(quote)}|{title}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


def validate_issue_fields(item):
    """校验单条外部问题字段（区分必填/可选）。

    返回 ``(values, None)`` 或 ``(None, error_message)``。字段缺失、类型
    或长度错误统一映射为 ``rejected[].reason="invalid_field"``；空串
    quote / original 交由 Quote Gate 决定具体拒绝原因。
    """
    if not isinstance(item, dict):
        return None, "问题条目必须是 JSON 对象"

    section_id = item.get("section_id")
    if not isinstance(section_id, str) or not section_id.strip() or len(section_id) > 100:
        return None, "section_id 必须是非空字符串且不超过 100 字符"
    section_id = section_id.strip()
    severity = item.get("severity")
    if not isinstance(severity, str) or severity not in _SEVERITIES:
        return None, "severity 必须是 danger/warning/info 之一"
    title = item.get("title")
    if not isinstance(title, str) or not title.strip() or len(title) > 500:
        return None, "title 必须是非空字符串且不超过 500 字符"
    quote = item.get("quote")
    if not isinstance(quote, str) or len(quote) > 5000:
        return None, "quote 必须是字符串且不超过 5000 字符"
    description = item.get("description")
    if not isinstance(description, str) or len(description) > 10000:
        return None, "description 必须是字符串且不超过 10000 字符"

    category = item.get("category")
    if category is not None and (not isinstance(category, str) or len(category) > 50):
        return None, "category 必须是字符串且不超过 50 字符"
    external_key = item.get("external_key")
    if external_key is not None and (not isinstance(external_key, str) or len(external_key) > 128):
        return None, "external_key 必须是字符串且不超过 128 字符"
    suggestion = item.get("suggestion")
    if suggestion is not None and (not isinstance(suggestion, str) or len(suggestion) > 5000):
        return None, "suggestion 必须是字符串且不超过 5000 字符"
    original = item.get("original")
    if original is not None and (not isinstance(original, str) or len(original) > 2000):
        return None, "original 必须是字符串且不超过 2000 字符"
    if original is not None and not original.strip():
        original = None
    confidence = item.get("confidence")
    if confidence is not None:
        # bool 是 int 子类，必须显式拒绝
        if isinstance(confidence, bool) or not isinstance(confidence, (int, float)):
            return None, "confidence 必须是 0-1 之间的数字"
        if not 0 <= confidence <= 1:
            return None, "confidence 必须在 [0, 1] 范围内"

    return {
        "section_id": section_id,
        "severity": severity,
        "title": title,
        "quote": quote,
        "description": description,
        "category": category,
        "external_key": external_key,
        "suggestion": suggestion,
        "original": original,
        "confidence": confidence,
    }, None


def _compose_description(description: str, quote: str) -> str:
    """``description`` 末尾追加原文引用以兼容旧 ``extract_quote()``。

    - base 为空：直接写 ``原文引用: {quote}``（不留前导 ``\n``）；
    - base 非空且已以 ``原文引用: {quote}`` / ``原文引用：{quote}`` 结尾：
      保持不重复追加。
    """
    base = (description or "").rstrip()
    marker_ascii = f"原文引用: {quote}"
    marker_fullwidth = f"原文引用：{quote}"
    if not base:
        return marker_ascii
    if base.endswith(marker_ascii) or base.endswith(marker_fullwidth):
        return base
    return f"{base}\n{marker_ascii}"


def _section_index(report: Report) -> dict[str, dict]:
    parsed = report.parsed_structure if isinstance(report.parsed_structure, dict) else {}
    sections = parsed.get("sections")
    if not isinstance(sections, list):
        return {}
    index: dict[str, dict] = {}
    for section in sections:
        if isinstance(section, dict) and section.get("id") is not None:
            index[str(section["id"])] = section
    return index


def _section_title(section: dict | None) -> str | None:
    if not section:
        return None
    title = section.get("title")
    if title is None:
        return None
    text = title if isinstance(title, str) else str(title)
    return text[:500] or None


def _build_highlight_pos(item: dict, dedupe_key: str, agent_run_ref, validation) -> dict:
    highlight_pos = {
        "type": "text",
        "nodeId": item["section_id"],
        "quote": item["quote"],
        "original": item.get("original"),
        "category": item.get("category", ""),
        "externalKey": dedupe_key,
        "dedupeKey": dedupe_key,
        "agentRunRef": agent_run_ref,
        "confidence": item.get("confidence"),
    }
    if validation.start_offset is not None and validation.end_offset is not None:
        highlight_pos["startOffset"] = validation.start_offset
        highlight_pos["endOffset"] = validation.end_offset
    return highlight_pos


def _exceeds_single_issue_payload_limit(
    report: Report,
    values: dict,
    dedupe_key: str,
    agent_run_ref,
    validation,
    section_title: str | None,
    issue_source: str,
) -> bool:
    """用生产 `_issue_dto` + `integration_response_size` 校验单条分页包络上限（≤24,576 B）。"""
    from datetime import datetime, timezone

    from .integration_service import (
        MAX_PAYLOAD_BYTES,
        _issue_dto,
        encode_cursor,
        integration_response_size,
    )

    probe_id = uuid.uuid4()
    probe_issue = AuditIssue(
        id=probe_id,
        report_id=report.id,
        severity=values["severity"],
        section=values["section_id"],
        section_title=section_title,
        title=values["title"],
        description=_compose_description(values["description"], values["quote"]),
        ai_suggestion=values["suggestion"],
        highlight_pos=_build_highlight_pos(values, dedupe_key, agent_run_ref, validation),
        status="待处理",
        issue_source=issue_source,
        element_type="text",
    )
    dto = _issue_dto(report, probe_issue)
    # 与 query_issues 传给 cap_paginated_payload 的实际结构对齐（含 created_at 与非空游标）
    dto["created_at"] = "9999-12-31T23:59:59.999999+00:00"
    worst_cursor = encode_cursor(
        datetime(9999, 12, 31, 23, 59, 59, 999999, tzinfo=timezone.utc),
        probe_id,
    )
    probe_envelope = {
        "items": [dto],
        "total": 1_000_000,
        "next_cursor": worst_cursor,
        "truncated": False,
    }
    return integration_response_size(probe_envelope) > MAX_PAYLOAD_BYTES


def _row_dedupe_keys(row: AuditIssue) -> tuple[list[str], str]:
    """既有行的去重键：``highlight_pos.externalKey`` 优先，``dedupeKey`` 次之，
    ``(section|normalize(quote)|title)`` 重算键兜底。"""
    highlight_pos = row.highlight_pos if isinstance(row.highlight_pos, dict) else {}
    primary_keys: list[str] = []
    for field in ("externalKey", "dedupeKey"):
        value = highlight_pos.get(field)
        if isinstance(value, str) and value.strip():
            primary_keys.append(value.strip())
    quote_text = highlight_pos.get("quote")
    if not isinstance(quote_text, str):
        quote_text = extract_quote({"description": row.description or ""})
    recomputed = compute_external_dedupe_key(
        row.section or "", quote_text, row.title or "",
    )
    return primary_keys, recomputed


def _stale_row_may_be_eliminated(
    row: AuditIssue,
    sections: dict[str, dict],
    normalized_texts: dict[str, str],
) -> bool:
    """消除前复检：既有行的原文引用是否已不在当前章节正文中。

    声明 ``scanned_section_ids`` 不构成消除依据——只读第一页就声明整节时，
    未读部分的引用仍在正文里，消除即数据丢失。无法核实（缺引用、引用短于
    ``QUOTE_MIN_CHARS``、章节已不存在或正文非字符串）一律 fail-closed 保留。
    """
    highlight_pos = row.highlight_pos if isinstance(row.highlight_pos, dict) else {}
    quote = highlight_pos.get("quote")
    if not isinstance(quote, str):
        quote = extract_quote({"description": row.description or ""})
    normalized_quote = normalize_quote_text(quote)
    if len(normalized_quote) < QUOTE_MIN_CHARS:
        return False
    section_id = row.section or ""
    section = sections.get(section_id)
    if section is None:
        return False
    full_text = section.get("full_text")
    if not isinstance(full_text, str):
        return False
    if section_id not in normalized_texts:
        normalized_texts[section_id] = normalize_quote_text(full_text)
    return normalized_quote not in normalized_texts[section_id]


def _apply_external_fields(existing: AuditIssue, values: dict, description: str, highlight_pos: dict, section_title) -> None:
    existing.section = values["section_id"]
    existing.title = values["title"]
    existing.section_title = section_title
    existing.severity = values["severity"]
    existing.description = description
    existing.ai_suggestion = values["suggestion"]
    existing.highlight_pos = highlight_pos
    existing.element_type = "text"


def _cap_write_result(result: ExternalIssuesWriteResult) -> ExternalIssuesWriteResult:
    """保证 HTTP #11 与 MCP 回写响应总包络 ≤ 24,576 B，保留准确计数。"""
    from .integration_service import MAX_PAYLOAD_BYTES, integration_response_size

    issues_list = list(result.issues)
    rejected_list = list(result.rejected)
    truncated = bool(result.truncated)

    def _envelope_dict() -> dict:
        return {
            "created": result.created,
            "updated": result.updated,
            "reopened": result.reopened,
            "preserved_handled": result.preserved_handled,
            "preserved_stale": result.preserved_stale,
            "eliminated": result.eliminated,
            "issues": issues_list,
            "rejected": rejected_list,
            "truncated": truncated,
        }

    while integration_response_size(_envelope_dict()) > MAX_PAYLOAD_BYTES and (
        issues_list or rejected_list
    ):
        truncated = True
        if len(issues_list) >= len(rejected_list):
            issues_list.pop()
        else:
            rejected_list.pop()

    return ExternalIssuesWriteResult(
        created=result.created,
        updated=result.updated,
        reopened=result.reopened,
        preserved_handled=result.preserved_handled,
        preserved_stale=result.preserved_stale,
        eliminated=result.eliminated,
        issues=issues_list,
        rejected=rejected_list,
        truncated=truncated,
    )


def _needs_row_lock(db: Session) -> bool:
    return db.get_bind().dialect.name != "sqlite"


def _lock_report_row(db: Session, report_id) -> None:
    """PostgreSQL 串行化同报告并发写（SQLite 测试环境不执行）。"""
    db.query(Report.id).filter(Report.id == report_id).with_for_update().first()


def write_external_issues(
    db: Session,
    *,
    report: Report,
    user,
    api_key=None,
    req: ExternalIssuesWriteRequest,
    ip_address: str | None = None,
    user_agent: str | None = None,
) -> ExternalIssuesWriteResult:
    """外部问题回写主入口。

    事务边界固定在锁内：本函数完成「写入/更新 + flush → log_action → commit」，
    Redis 锁释放必然发生在 commit 之后（FR-M17a：已删除 auto_commit 参数，
    HTTP/MCP 调用方一律不得提前放锁后再提交）。
    """
    sections = _section_index(report)
    require_original = req.issue_source == "huaanwork_typo"

    rejected: list[dict] = []
    pending: list[dict] = []
    seen_keys: set[str] = set()

    for index, raw_item in enumerate(req.issues):
        raw_external_key = raw_item.get("external_key") if isinstance(raw_item, dict) else None
        values, error = validate_issue_fields(raw_item)
        if error is not None:
            rejected.append({
                "index": index,
                "external_key": raw_external_key[:128] if isinstance(raw_external_key, str) else None,
                "reason": "invalid_field",
                "message": error,
            })
            continue

        section = sections.get(values["section_id"])
        if section is None:
            rejected.append({
                "index": index,
                "external_key": values["external_key"],
                "reason": "section_not_found",
                "message": _REJECT_MESSAGES["section_not_found"],
            })
            continue

        validation = validate_external_issue_quote(
            section.get("full_text"),
            values["quote"],
            original=values["original"],
            require_original=require_original,
        )
        if not validation.ok:
            reason = validation.reason or "invalid_field"
            rejected.append({
                "index": index,
                "external_key": values["external_key"],
                "reason": reason,
                "message": _REJECT_MESSAGES.get(reason, "问题未通过 Quote Gate"),
            })
            continue

        dedupe_key = compute_external_dedupe_key(
            values["section_id"], values["quote"], values["title"], values["external_key"],
        )
        section_title = _section_title(section)
        if _exceeds_single_issue_payload_limit(
            report,
            values,
            dedupe_key,
            req.agent_run_ref,
            validation,
            section_title,
            req.issue_source,
        ):
            rejected.append({
                "index": index,
                "external_key": values["external_key"],
                "reason": "payload_too_large",
                "message": _REJECT_MESSAGES["payload_too_large"],
            })
            continue
        if dedupe_key in seen_keys:
            rejected.append({
                "index": index,
                "external_key": values["external_key"],
                "reason": "duplicate_in_batch",
                "message": "同一批次内 dedupe_key 重复（先到先得）",
            })
            continue
        seen_keys.add(dedupe_key)

        pending.append({
            "index": index,
            "values": values,
            "dedupe_key": dedupe_key,
            "validation": validation,
            "section_title": section_title,
        })

    # ---- Redis 互斥锁（冲突检测必须在 Redis 降级 try/except 之外）----
    token = uuid.uuid4().hex
    lock_key = f"lock:integration:ext_issues:{report.id}:{req.issue_source}"
    redis_client = None
    lock_held = False
    try:
        redis_client = get_redis()
        acquired = redis_client.set(lock_key, token, nx=True, ex=_LOCK_TTL_SECONDS)
    except Exception as exc:  # noqa: BLE001 — 仅网络/连接等 Redis 故障降级
        logger.warning(
            "外部回写 Redis 锁不可用，降级为数据库行锁 report_id=%s issue_source=%s err=%s",
            report.id, req.issue_source, exc,
        )
        redis_client = None
    else:
        if not acquired:
            raise ConcurrentWriteError("相同报告与来源正在回写")
        lock_held = True

    try:
        if _needs_row_lock(db):
            _lock_report_row(db, report.id)

        existing_rows = (
            db.query(AuditIssue)
            .filter(
                AuditIssue.report_id == report.id,
                AuditIssue.issue_source == req.issue_source,
            )
            .all()
        )
        primary_index: dict[str, AuditIssue] = {}
        recompute_index: dict[str, AuditIssue] = {}
        for row in existing_rows:
            primary_keys, recomputed = _row_dedupe_keys(row)
            for key in primary_keys:
                primary_index.setdefault(key, row)
            recompute_index.setdefault(recomputed, row)

        created = 0
        updated = 0
        reopened = 0
        preserved_handled = 0
        matched_ids: set[uuid.UUID] = set()
        created_ids: set[uuid.UUID] = set()
        resolved_row_ids: set[uuid.UUID] = set()
        entries: list[dict] = []

        for entry in pending:
            values = entry["values"]
            dedupe_key = entry["dedupe_key"]
            highlight_pos = _build_highlight_pos(
                values, dedupe_key, req.agent_run_ref, entry["validation"],
            )
            description = _compose_description(values["description"], values["quote"])
            section_title = entry["section_title"]
            existing = primary_index.get(dedupe_key) or recompute_index.get(dedupe_key)
            if existing is not None and existing.id in resolved_row_ids:
                rejected.append({
                    "index": entry["index"],
                    "external_key": values["external_key"],
                    "reason": "duplicate_in_batch",
                    "message": "同一批次内多个条目解析为同一问题（先到先得）",
                })
                continue
            action = None

            if existing is None:
                issue = AuditIssue(
                    id=uuid.uuid4(),
                    report_id=report.id,
                    severity=values["severity"],
                    section=values["section_id"],
                    section_title=section_title,
                    title=values["title"],
                    description=description,
                    ai_suggestion=values["suggestion"],
                    highlight_pos=highlight_pos,
                    status="待处理",
                    issue_source=req.issue_source,
                    element_type="text",
                )
                db.add(issue)
                primary_index[dedupe_key] = issue
                recomputed_key = compute_external_dedupe_key(
                    values["section_id"], values["quote"], values["title"],
                )
                recompute_index.setdefault(recomputed_key, issue)
                created_ids.add(issue.id)
                created += 1
                action = "created"
            elif existing.status == "待处理":
                _apply_external_fields(
                    existing, values, description, highlight_pos, section_title,
                )
                updated += 1
                matched_ids.add(existing.id)
                action = "updated"
                issue = existing
            elif existing.status == "已消除":
                # 系统复活：直写数据库状态，不经用户状态机
                _apply_external_fields(
                    existing, values, description, highlight_pos, section_title,
                )
                existing.status = "待处理"
                existing.handler = None
                existing.handled_at = None
                reopened += 1
                matched_ids.add(existing.id)
                action = "reopened"
                issue = existing
            else:
                # HUMAN_PRESERVED_STATUSES 与历史遗留「已处理」均 fail-safe：
                # 不改正文、不改状态
                preserved_handled += 1
                matched_ids.add(existing.id)
                action = "preserved_handled"
                issue = existing

            resolved_row_ids.add(issue.id)
            entries.append({
                "index": entry["index"],
                "issue": issue,
                "dedupe_key": dedupe_key,
                "action": action,
            })

        # 新行 URL/响应构造前 flush（显式 id 已保证非 None，仍按契约 flush）
        db.flush()

        eliminated = 0
        preserved_stale = 0
        if req.sync_mode == "diff" and req.scanned_section_ids:
            scanned_ids = [
                sid.strip() for sid in req.scanned_section_ids
                if isinstance(sid, str) and sid.strip()
            ]
            if scanned_ids:
                protected_ids = matched_ids | created_ids
                stale_query = db.query(AuditIssue).filter(
                    AuditIssue.report_id == report.id,
                    AuditIssue.issue_source == req.issue_source,
                    AuditIssue.section.in_(scanned_ids),
                    AuditIssue.status == "待处理",
                )
                if protected_ids:
                    stale_query = stale_query.filter(AuditIssue.id.notin_(protected_ids))
                stale_rows = stale_query.all()
                normalized_texts: dict[str, str] = {}
                eliminable_ids = [
                    row.id for row in stale_rows
                    if _stale_row_may_be_eliminated(row, sections, normalized_texts)
                ]
                preserved_stale = len(stale_rows) - len(eliminable_ids)
                if eliminable_ids:
                    eliminated = db.query(AuditIssue).filter(
                        AuditIssue.id.in_(eliminable_ids),
                        AuditIssue.status == "待处理",
                    ).update({"status": "已消除"}, synchronize_session=False)

        issues_payload = [
            {
                "index": entry["index"],
                "issue_id": str(entry["issue"].id),
                "external_key": entry["dedupe_key"],
                "action": entry["action"],
                "workbench_issue_url": build_workbench_url(report.id, entry["issue"].id),
            }
            for entry in entries
        ]

        log_action(
            db,
            user_id=user.id,
            action="write_external_issues",
            target_type="report",
            target_id=str(report.id),
            new_value={
                "key_prefix": getattr(api_key, "key_prefix", None) if api_key is not None else None,
                "issue_source": req.issue_source,
                "created": created,
                "updated": updated,
                "reopened": reopened,
                "preserved_handled": preserved_handled,
                "preserved_stale": preserved_stale,
                "eliminated": int(eliminated or 0),
            },
            ip_address=ip_address,
            user_agent=user_agent,
        )

        # 事务边界（FR-M17a）：commit 必须在同一 Redis 锁内完成 ——
        # finally 的锁释放必然发生在 commit 之后。
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        if lock_held and redis_client is not None:
            try:
                redis_client.eval(_LOCK_RELEASE_LUA, 1, lock_key, token)
            except Exception as exc:  # noqa: BLE001 — 释放失败仅告警
                logger.warning(
                    "外部回写 Redis 锁释放失败 report_id=%s issue_source=%s err=%s",
                    report.id, req.issue_source, exc,
                )

    return _cap_write_result(
        ExternalIssuesWriteResult(
            created=created,
            updated=updated,
            reopened=reopened,
            preserved_handled=preserved_handled,
            preserved_stale=preserved_stale,
            eliminated=int(eliminated or 0),
            issues=issues_payload,
            rejected=rejected,
        )
    )
