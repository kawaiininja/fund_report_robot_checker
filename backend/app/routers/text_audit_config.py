"""通道 C（文字 AI 审核）规则可配置化 — REST API

写接口统一事务模式：
1) 校验（reason 非空 / normalize strict / code 白名单 / 片段占位符）
2) 应用字段修改（行级乐观锁由 bump_and_log_change 校验）
3) bump_and_log_change → ConfigChangeLog + ruleset_revision 递增（同事务）
4) db.commit()
5) commit 成功后 broadcast_reload(new_rev)（失败仅 warning，不影响响应）
   + 本进程 invalidate() 快照缓存
"""

from __future__ import annotations

import logging
import re
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import get_current_user, require_role
from ..models.models import (
    TextAuditConfig,
    TextAuditPromptSegment,
    TextAuditRule,
    User,
)
from ..schemas.text_audit_config import (
    EXEC_PARAM_SPECS,
    BatchImportOut,
    BatchImportRequest,
    ExecParamListOut,
    ExecParamOut,
    ExecParamsUpdate,
    PreviewOut,
    ReloadOut,
    RuleCreate,
    RuleListOut,
    RuleOut,
    RuleUpdate,
    SegmentCreate,
    SegmentListOut,
    SegmentOut,
    SegmentUpdate,
)
from ..services import text_audit_config_service as svc
from ..services.prompt_assembler import (
    SEGMENT_PLACEHOLDER_WHITELIST,
    build_section_prompt,
    validate_segment_placeholders,
)
from ..services.rule_version_service import get_current_ruleset_revision
from ..services.worker_sync_service import broadcast_reload

router = APIRouter()
logger = logging.getLogger(__name__)

# ---- 白名单（spec §3.6） ----

DIMENSION_CODES = frozenset({
    "disclosure_completeness",
    "text_compliance",
    "risk_disclosure",
    "format_norm",
    "semantic_consistency",
})
SECTION_CODES = frozenset({f"sec{i}" for i in range(1, 8)})
RULE_TYPES = frozenset({"dimension", "section_requirement", "banned_word"})
SEVERITIES = frozenset({"danger", "warning", "info"})

# ---- 预览占位常量：绝不注入真实报告内容 ----

PREVIEW_SECTION_TITLE = "（示例章节标题）"
PREVIEW_SECTION_TEXT = "（示例章节正文）"

MAX_SEGMENT_TEMPLATE_CHARS = 4000
BATCH_IMPORT_LIMIT = 200
# 连续空白 run 上限（空格/制表/换行等）；超过即拒绝（spec §3.4.2 病态空白）
MAX_WHITESPACE_RUN = 50

_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0b-\x1f\x7f]")
_WHITESPACE_RUN_RE = re.compile(rf"\s{{{MAX_WHITESPACE_RUN + 1},}}")
_WORD_SPLIT_RE = re.compile(r"[\s,，、;；]+")


# ---- 校验助手 ----


def _err(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _require_reason(reason: str | None) -> str:
    if reason is None or not reason.strip():
        raise _err(400, "REASON_REQUIRED", "必须填写变更原因 reason")
    return reason.strip()


def _normalize_strict(raw: str | None) -> str:
    try:
        return svc.normalize_report_type(raw, strict=True)
    except ValueError as e:
        raise _err(400, "UNKNOWN_REPORT_TYPE", str(e))


def _parse_uuid(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except ValueError:
        raise _err(404, "NOT_FOUND", "记录不存在")


def _validate_rule_code(rule_type: str, code: str) -> None:
    if rule_type == "dimension" and code not in DIMENSION_CODES:
        raise _err(
            400, "CODE_NOT_IN_WHITELIST",
            f"维度 code {code!r} 不在白名单内，允许值：{sorted(DIMENSION_CODES)}",
        )
    if rule_type == "section_requirement" and code not in SECTION_CODES:
        raise _err(
            400, "CODE_NOT_IN_WHITELIST",
            f"章节要求 code {code!r} 不在白名单内，允许值：{sorted(SECTION_CODES)}",
        )


def _validate_severity(severity: str) -> None:
    if severity not in SEVERITIES:
        raise _err(
            400, "INVALID_SEVERITY",
            f"default_severity {severity!r} 非法，允许值：{sorted(SEVERITIES)}",
        )


def _validate_template_text(segment_key: str, raw: str) -> str:
    """片段模板校验（spec §3.4.2）：strip / 长度 / 控制字符 / 病态空白 / 占位符白名单。

    病态空白在 strip 前对原始输入判定——否则首尾的超长空白 run 会被 strip
    静默吞掉而绕过拒绝。
    """
    if _WHITESPACE_RUN_RE.search(raw):
        raise _err(
            400, "INVALID_SEGMENT_TEMPLATE",
            f"片段含超长连续空白（上限 {MAX_WHITESPACE_RUN} 个连续空白字符）",
        )
    text = raw.strip()
    if not text:
        raise _err(400, "INVALID_SEGMENT_TEMPLATE", "片段内容不能为空")
    if len(text) > MAX_SEGMENT_TEMPLATE_CHARS:
        raise _err(
            400, "INVALID_SEGMENT_TEMPLATE",
            f"片段长度 {len(text)} 超过上限 {MAX_SEGMENT_TEMPLATE_CHARS}",
        )
    if _CONTROL_CHAR_RE.search(text):
        raise _err(400, "INVALID_SEGMENT_TEMPLATE", "片段含 NUL/控制字符")
    try:
        validate_segment_placeholders(segment_key, text)
    except ValueError as e:
        raise _err(400, "INVALID_SEGMENT_TEMPLATE", str(e))
    return text


def _validate_segment_identity(segment_key: str, dimension_code: str) -> None:
    if segment_key not in SEGMENT_PLACEHOLDER_WHITELIST:
        raise _err(
            400, "UNKNOWN_SEGMENT_KEY",
            f"未知 segment_key {segment_key!r}，允许值：{sorted(SEGMENT_PLACEHOLDER_WHITELIST)}",
        )
    if segment_key == "dimension_extra":
        if not dimension_code:
            raise _err(
                400, "DIMENSION_CODE_REQUIRED",
                "dimension_extra 片段必须指定 dimension_code",
            )
        if dimension_code not in DIMENSION_CODES:
            raise _err(
                400, "CODE_NOT_IN_WHITELIST",
                f"dimension_code {dimension_code!r} 不在白名单内，允许值：{sorted(DIMENSION_CODES)}",
            )
    elif dimension_code:
        raise _err(
            400, "DIMENSION_CODE_FORBIDDEN",
            f"片段 {segment_key!r} 的 dimension_code 必须为空字符串",
        )


# ---- 事务收尾 ----


def _commit_broadcast_invalidate(db: Session, new_rev: int) -> bool:
    """commit → 广播 reload（失败仅 warning）→ 本进程缓存失效。"""
    db.commit()
    ok = broadcast_reload(new_rev)
    if not ok:
        logger.warning("reload 广播失败（revision=%s），worker 依赖轮询兜底", new_rev)
    svc.invalidate()
    return ok


# ---- DTO 转换 ----


def _rule_out(row: TextAuditRule, *, effective=None, inherited=None) -> RuleOut:
    return RuleOut(
        id=str(row.id), rule_type=row.rule_type, code=row.code, name=row.name,
        content=row.content, default_severity=row.default_severity,
        report_type=row.report_type, enabled=row.enabled,
        sort_order=row.sort_order, version=row.version,
        effective=effective, inherited=inherited,
    )


def _segment_out(row: TextAuditPromptSegment) -> SegmentOut:
    return SegmentOut(
        id=str(row.id), segment_key=row.segment_key,
        dimension_code=row.dimension_code, template_text=row.template_text,
        report_type=row.report_type, enabled=row.enabled, version=row.version,
    )


def _exec_out(row: TextAuditConfig) -> ExecParamOut:
    return ExecParamOut(
        id=str(row.id), key=row.key, value=row.value,
        report_type=row.report_type, version=row.version,
        description=row.description,
    )


def _report_types_for_read(canonical: str) -> tuple[str, ...]:
    return ("",) if canonical == "" else ("", canonical)


# ============================================================
# 规则
# ============================================================


@router.get("/rules", response_model=RuleListOut)
async def list_rules(
    report_type: str | None = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("auditor")),
):
    """规则列表：全局行 + 指定报告类型行，标注 effective/inherited。"""
    canonical = svc.normalize_report_type(report_type, strict=False)
    rows = (
        db.query(TextAuditRule)
        .filter(TextAuditRule.report_type.in_(_report_types_for_read(canonical)))
        .order_by(TextAuditRule.rule_type, TextAuditRule.sort_order, TextAuditRule.code)
        .all()
    )
    type_keys = {
        (r.rule_type, r.code) for r in rows
        if canonical != "" and r.report_type == canonical
    }

    items = []
    for r in rows:
        if canonical == "":
            effective, inherited = True, False
        elif r.report_type == canonical:
            effective, inherited = True, False
        else:
            # 全局行：inherited=True（来源为全局继承）；被类型行覆盖时 effective=False
            overridden = (r.rule_type, r.code) in type_keys
            effective, inherited = not overridden, True
        items.append(_rule_out(r, effective=effective, inherited=inherited))
    return RuleListOut(report_type=canonical, items=items)


@router.post("/rules", response_model=RuleOut, status_code=status.HTTP_201_CREATED)
async def create_rule(
    body: RuleCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """新建规则（维度/章节要求走 code 白名单；禁用词 code 自由）。"""
    reason = _require_reason(body.reason)
    rule_type = body.rule_type.strip()
    if rule_type not in RULE_TYPES:
        raise _err(
            400, "INVALID_RULE_TYPE",
            f"rule_type {body.rule_type!r} 非法，允许值：{sorted(RULE_TYPES)}",
        )
    code = body.code.strip()
    if not code:
        raise _err(400, "INVALID_CODE", "code 不能为空")
    name = body.name.strip()
    if not name:
        raise _err(400, "INVALID_NAME", "name 不能为空")
    _validate_rule_code(rule_type, code)
    _validate_severity(body.default_severity)
    canonical = _normalize_strict(body.report_type)

    exists = db.query(TextAuditRule).filter_by(
        rule_type=rule_type, code=code, report_type=canonical,
    ).first()
    if exists is not None:
        raise _err(409, "DUPLICATE_CODE", f"规则 {rule_type}/{code}（{canonical or '全局'}）已存在")

    row = TextAuditRule(
        id=uuid.uuid4(), rule_type=rule_type, code=code,
        name=name, content=body.content,
        default_severity=body.default_severity, report_type=canonical,
        enabled=body.enabled, sort_order=body.sort_order,
    )
    try:
        db.add(row)
        new_rev = svc.bump_and_log_change(
            db, operator_id=current_user.id, reason=reason,
            table_name="text_audit_rule", record_id=str(row.id), action="create",
            old=None,
            new={"rule_type": rule_type, "code": code, "report_type": canonical},
            changed_fields=None,
        )
    except IntegrityError:
        db.rollback()
        raise _err(409, "DUPLICATE_CODE", f"规则 {rule_type}/{code}（{canonical or '全局'}）已存在")
    _commit_broadcast_invalidate(db, new_rev)
    return _rule_out(row)


@router.post("/rules/batch-import", response_model=BatchImportOut)
async def batch_import_rules(
    body: BatchImportRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """批量导入禁用词：逐条 savepoint flush，唯一约束冲突仅入 skipped，绝不整单 500。

    单事务 + 单次 revision bump + 单条审计（action='batch_import'）。
    """
    reason = _require_reason(body.reason)
    canonical = _normalize_strict(body.report_type)

    raw_words = body.words if body.words is not None else (
        _WORD_SPLIT_RE.split(body.text) if body.text else []
    )
    # 去重保序 + 去空白
    words: list[str] = []
    seen: set[str] = set()
    for w in raw_words:
        word = w.strip()
        if word and word not in seen:
            seen.add(word)
            words.append(word)
    if not words:
        raise _err(400, "EMPTY_IMPORT", "words 或 text 至少提供一个非空禁用词")
    if len(words) > BATCH_IMPORT_LIMIT:
        raise _err(
            400, "BATCH_LIMIT_EXCEEDED",
            f"单次最多导入 {BATCH_IMPORT_LIMIT} 个，收到 {len(words)} 个",
        )

    existing = _existing_banned_codes(db, canonical)
    created: list[str] = []
    created_ids: list[str] = []
    skipped: list[str] = []

    for word in words:
        if word in existing:
            skipped.append(word)
            continue
        row = TextAuditRule(
            id=uuid.uuid4(), rule_type="banned_word", code=word, name=word,
            content="批量导入禁用词", report_type=canonical, enabled=True, sort_order=0,
        )
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
        except IntegrityError:
            # 并发竞态：预检查后他事务插入同 code → 该词跳过，批次继续
            if row in db:
                db.expunge(row)
            skipped.append(word)
            existing.add(word)
            continue
        created.append(word)
        created_ids.append(str(row.id))
        existing.add(word)

    if created:
        new_rev = svc.bump_and_log_change(
            db, operator_id=current_user.id, reason=reason,
            table_name="text_audit_rule", record_id=created_ids[0],
            action="batch_import",
            old=None, new={"created": created, "report_type": canonical},
            changed_fields=None,
        )
        _commit_broadcast_invalidate(db, new_rev)

    return BatchImportOut(created=created, skipped=skipped)


def _existing_banned_codes(db: Session, report_type: str) -> set[str]:
    rows = (
        db.query(TextAuditRule.code)
        .filter(
            TextAuditRule.rule_type == "banned_word",
            TextAuditRule.report_type == report_type,
        )
        .all()
    )
    return {r[0] for r in rows}


@router.put("/rules/{rule_id}", response_model=RuleOut)
async def update_rule(
    rule_id: str,
    body: RuleUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """更新规则（乐观锁 expected_version；dimension/section_requirement 禁改 code）。"""
    reason = _require_reason(body.reason)
    row = db.query(TextAuditRule).filter(TextAuditRule.id == _parse_uuid(rule_id)).first()
    if row is None:
        raise _err(404, "NOT_FOUND", "规则不存在")

    changed: dict[str, dict] = {}

    if body.code is not None and body.code.strip() != row.code:
        if row.rule_type in ("dimension", "section_requirement"):
            raise _err(
                400, "IDENTITY_CHANGE_FORBIDDEN",
                f"{row.rule_type} 行不允许修改 code（固定白名单编码）",
            )
        new_code = body.code.strip()
        if not new_code:
            raise _err(400, "INVALID_CODE", "code 不能为空")
        dup = db.query(TextAuditRule).filter(
            TextAuditRule.rule_type == row.rule_type,
            TextAuditRule.code == new_code,
            TextAuditRule.report_type == row.report_type,
            TextAuditRule.id != row.id,
        ).first()
        if dup is not None:
            raise _err(409, "DUPLICATE_CODE", f"禁用词 {new_code!r} 已存在")
        changed["code"] = {"old": row.code, "new": new_code}
        row.code = new_code

    if body.name is not None:
        new_name = body.name.strip()
        if not new_name:
            raise _err(400, "INVALID_NAME", "name 不能为空")
        if new_name != row.name:
            changed["name"] = {"old": row.name, "new": new_name}
            row.name = new_name
    if body.content is not None and body.content != row.content:
        changed["content"] = {"old": row.content, "new": body.content}
        row.content = body.content
    if body.default_severity is not None and body.default_severity != row.default_severity:
        _validate_severity(body.default_severity)
        changed["default_severity"] = {"old": row.default_severity, "new": body.default_severity}
        row.default_severity = body.default_severity
    if body.enabled is not None and body.enabled != row.enabled:
        changed["enabled"] = {"old": row.enabled, "new": body.enabled}
        row.enabled = body.enabled
    if body.sort_order is not None and body.sort_order != row.sort_order:
        changed["sort_order"] = {"old": row.sort_order, "new": body.sort_order}
        row.sort_order = body.sort_order

    if not changed:
        raise _err(400, "NO_CHANGES", "未修改任何字段")

    try:
        new_rev = svc.bump_and_log_change(
            db, operator_id=current_user.id, reason=reason,
            table_name="text_audit_rule", record_id=str(row.id), action="update",
            old={k: v["old"] for k, v in changed.items()} or None,
            new={k: v["new"] for k, v in changed.items()} or None,
            changed_fields=changed or None,
            record=row, expected_record_version=body.expected_version,
        )
    except svc.ConflictError as e:
        db.rollback()
        raise _err(409, "VERSION_CONFLICT", str(e))
    _commit_broadcast_invalidate(db, new_rev)
    return _rule_out(row)


@router.delete("/rules/{rule_id}")
async def delete_rule(
    rule_id: str,
    reason: str | None = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """删除规则：仅类型覆盖行可删；全局行请用 enabled=false 停用。"""
    reason = _require_reason(reason)
    row = db.query(TextAuditRule).filter(TextAuditRule.id == _parse_uuid(rule_id)).first()
    if row is None:
        raise _err(404, "NOT_FOUND", "规则不存在")
    if row.report_type == "":
        raise _err(
            400, "GLOBAL_ROW_DELETE_FORBIDDEN",
            "全局规则行不可删除，请改用 enabled=false 停用",
        )

    old = {
        "rule_type": row.rule_type, "code": row.code, "name": row.name,
        "report_type": row.report_type, "enabled": row.enabled,
    }
    db.delete(row)
    new_rev = svc.bump_and_log_change(
        db, operator_id=current_user.id, reason=reason,
        table_name="text_audit_rule", record_id=str(row.id), action="delete",
        old=old, new=None, changed_fields=None,
    )
    _commit_broadcast_invalidate(db, new_rev)
    return {"success": True, "id": rule_id}


# ============================================================
# Prompt 片段
# ============================================================


@router.get("/prompt-segments", response_model=SegmentListOut)
async def list_prompt_segments(
    report_type: str | None = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("auditor")),
):
    """片段列表：全局行 + 指定报告类型行。"""
    canonical = svc.normalize_report_type(report_type, strict=False)
    rows = (
        db.query(TextAuditPromptSegment)
        .filter(TextAuditPromptSegment.report_type.in_(_report_types_for_read(canonical)))
        .order_by(
            TextAuditPromptSegment.segment_key,
            TextAuditPromptSegment.dimension_code,
            TextAuditPromptSegment.report_type,
        )
        .all()
    )
    return SegmentListOut(
        report_type=canonical, items=[_segment_out(r) for r in rows]
    )


@router.post(
    "/prompt-segments", response_model=SegmentOut, status_code=status.HTTP_201_CREATED
)
async def create_prompt_segment(
    body: SegmentCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """新建片段（全局或类型覆盖 / dimension_extra）。"""
    reason = _require_reason(body.reason)
    segment_key = body.segment_key.strip()
    dimension_code = (body.dimension_code or "").strip()
    _validate_segment_identity(segment_key, dimension_code)
    template = _validate_template_text(segment_key, body.template_text)
    canonical = _normalize_strict(body.report_type)

    exists = db.query(TextAuditPromptSegment).filter_by(
        segment_key=segment_key, dimension_code=dimension_code, report_type=canonical,
    ).first()
    if exists is not None:
        raise _err(409, "DUPLICATE_SEGMENT", "同 (segment_key, dimension_code, report_type) 片段已存在")

    row = TextAuditPromptSegment(
        id=uuid.uuid4(), segment_key=segment_key, dimension_code=dimension_code,
        template_text=template, report_type=canonical, enabled=body.enabled,
    )
    try:
        db.add(row)
        new_rev = svc.bump_and_log_change(
            db, operator_id=current_user.id, reason=reason,
            table_name="text_audit_prompt_segment", record_id=str(row.id),
            action="create",
            old=None,
            new={"segment_key": segment_key, "dimension_code": dimension_code,
                 "report_type": canonical},
            changed_fields=None,
        )
    except IntegrityError:
        db.rollback()
        raise _err(409, "DUPLICATE_SEGMENT", "同 (segment_key, dimension_code, report_type) 片段已存在")
    _commit_broadcast_invalidate(db, new_rev)
    return _segment_out(row)


@router.put("/prompt-segments/{segment_id}", response_model=SegmentOut)
async def update_prompt_segment(
    segment_id: str,
    body: SegmentUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """更新片段：禁改 segment_key/dimension_code/report_type 身份字段（删建类型行替代）。"""
    reason = _require_reason(body.reason)
    row = (
        db.query(TextAuditPromptSegment)
        .filter(TextAuditPromptSegment.id == _parse_uuid(segment_id))
        .first()
    )
    if row is None:
        raise _err(404, "NOT_FOUND", "片段不存在")

    if body.segment_key is not None and body.segment_key.strip() != row.segment_key:
        raise _err(
            400, "IDENTITY_CHANGE_FORBIDDEN",
            "不允许修改 segment_key（身份字段）；如需变更请 DELETE 该类型覆盖行后重建",
        )
    if body.dimension_code is not None and body.dimension_code.strip() != row.dimension_code:
        raise _err(
            400, "IDENTITY_CHANGE_FORBIDDEN",
            "不允许修改 dimension_code（身份字段）；如需变更请 DELETE 该类型覆盖行后重建",
        )
    if body.report_type is not None and body.report_type.strip() != row.report_type:
        raise _err(
            400, "IDENTITY_CHANGE_FORBIDDEN",
            "不允许修改 report_type（身份字段）；如需变更请 DELETE 该类型覆盖行后重建",
        )

    changed: dict[str, dict] = {}
    if body.template_text is not None and body.template_text.strip() != row.template_text:
        template = _validate_template_text(row.segment_key, body.template_text)
        changed["template_text"] = {"old": row.template_text, "new": template}
        row.template_text = template
    if body.enabled is not None and body.enabled != row.enabled:
        changed["enabled"] = {"old": row.enabled, "new": body.enabled}
        row.enabled = body.enabled

    if not changed:
        raise _err(400, "NO_CHANGES", "未修改任何字段")

    try:
        new_rev = svc.bump_and_log_change(
            db, operator_id=current_user.id, reason=reason,
            table_name="text_audit_prompt_segment", record_id=str(row.id),
            action="update",
            old={k: v["old"] for k, v in changed.items()} or None,
            new={k: v["new"] for k, v in changed.items()} or None,
            changed_fields=changed or None,
            record=row, expected_record_version=body.expected_version,
        )
    except svc.ConflictError as e:
        db.rollback()
        raise _err(409, "VERSION_CONFLICT", str(e))
    _commit_broadcast_invalidate(db, new_rev)
    return _segment_out(row)


@router.delete("/prompt-segments/{segment_id}")
async def delete_prompt_segment(
    segment_id: str,
    reason: str | None = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """删除片段：仅类型覆盖行可删（恢复继承全局行）；全局行 → 400。"""
    reason = _require_reason(reason)
    row = (
        db.query(TextAuditPromptSegment)
        .filter(TextAuditPromptSegment.id == _parse_uuid(segment_id))
        .first()
    )
    if row is None:
        raise _err(404, "NOT_FOUND", "片段不存在")
    if row.report_type == "":
        raise _err(
            400, "GLOBAL_ROW_DELETE_FORBIDDEN",
            "全局片段行不可删除，请改用 enabled=false 停用",
        )

    old = {
        "segment_key": row.segment_key, "dimension_code": row.dimension_code,
        "report_type": row.report_type, "enabled": row.enabled,
    }
    db.delete(row)
    new_rev = svc.bump_and_log_change(
        db, operator_id=current_user.id, reason=reason,
        table_name="text_audit_prompt_segment", record_id=str(row.id),
        action="delete", old=old, new=None, changed_fields=None,
    )
    _commit_broadcast_invalidate(db, new_rev)
    return {"success": True, "id": segment_id}


# ============================================================
# 执行参数
# ============================================================


@router.get("/exec-params", response_model=ExecParamListOut)
async def list_exec_params(
    report_type: str | None = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("auditor")),
):
    """执行参数 KV 列表：全局行 + 指定报告类型行。"""
    canonical = svc.normalize_report_type(report_type, strict=False)
    rows = (
        db.query(TextAuditConfig)
        .filter(TextAuditConfig.report_type.in_(_report_types_for_read(canonical)))
        .order_by(TextAuditConfig.key, TextAuditConfig.report_type)
        .all()
    )
    return ExecParamListOut(report_type=canonical, items=[_exec_out(r) for r in rows])


def _scoped_exec_values(
    db: Session,
    canonical: str,
    global_overlay: dict[str, float] | None = None,
    exclude_key: str | None = None,
) -> dict[str, float]:
    """某作用域生效值 = 内置默认 → 全局行 → global_overlay → 类型行。

    - global_overlay：尚未落库的全局层更新（PUT 请求体内的全局写入）。
    - exclude_key：重算时排除的类型行 key（DELETE 前预演「删掉这行后」的生效值）。
    PUT 跨作用域联动校验与 DELETE 预演共用本函数，避免两份合并逻辑漂移。
    """
    values: dict[str, float] = {
        k: float(v) for k, v in svc.get_builtin_snapshot().exec_params.items()
    }

    def _apply(rows, skip_key: str | None = None) -> None:
        for row in rows:
            if row.key not in EXEC_PARAM_SPECS or row.key == skip_key:
                continue
            try:
                values[row.key] = float(row.value)
            except (TypeError, ValueError):
                pass

    _apply(
        db.query(TextAuditConfig).filter(TextAuditConfig.report_type == "").all()
    )
    if global_overlay:
        for key, value in global_overlay.items():
            values[key] = value
    if canonical != "":
        _apply(
            db.query(TextAuditConfig)
            .filter(TextAuditConfig.report_type == canonical)
            .all(),
            skip_key=exclude_key,
        )
    return values


def _linkage_violation(values: dict[str, float], context: str) -> HTTPException | None:
    """llm_call_timeout_sec < section_timeout_sec 不变量检查；违反返回 400 错误。"""
    if values["llm_call_timeout_sec"] < values["section_timeout_sec"]:
        return None
    return _err(
        400, "EXEC_PARAM_LINKED_VIOLATION",
        f"{context}：必须满足 llm_call_timeout_sec < section_timeout_sec"
        f"（{values['llm_call_timeout_sec']:g} >= {values['section_timeout_sec']:g}）",
    )


@router.put("/exec-params", response_model=ExecParamListOut)
async def update_exec_params(
    body: ExecParamsUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """批量 upsert 执行参数：单事务，任一 key 版本冲突整单 409。"""
    reason = _require_reason(body.reason)
    canonical = _normalize_strict(body.report_type)

    for item in body.updates:
        if item.key not in EXEC_PARAM_SPECS:
            raise _err(
                400, "UNKNOWN_EXEC_KEY",
                f"未知执行参数 {item.key!r}，允许值：{sorted(EXEC_PARAM_SPECS)}",
            )

    # 联动校验：llm_call_timeout_sec < section_timeout_sec（本请求叠加生效值后判定）
    # 类型作用域写入叠在类型层之上；全局写入作为全局层 overlay 传入。
    if canonical == "":
        effective = _scoped_exec_values(
            db, "", global_overlay={i.key: i.value for i in body.updates}
        )
    else:
        effective = _scoped_exec_values(db, canonical)
        for item in body.updates:
            effective[item.key] = item.value
    violation = _linkage_violation(effective, "当前生效值")
    if violation is not None:
        raise violation

    # 全局作用域写入会传导到所有类型覆盖作用域：逐一重算各 report_type
    # 生效值校验联动不变量，任一作用域将违规则整单 400。
    if canonical == "":
        override_types = [
            r[0]
            for r in db.query(TextAuditConfig.report_type)
            .filter(TextAuditConfig.report_type != "")
            .distinct()
            .all()
        ]
        for rt in override_types:
            scoped = _scoped_exec_values(
                db, rt, global_overlay={i.key: i.value for i in body.updates}
            )
            violation = _linkage_violation(scoped, f"report_type={rt!r} 生效值将违反约束")
            if violation is not None:
                raise violation

    try:
        for item in body.updates:
            spec = EXEC_PARAM_SPECS[item.key]
            stored = str(int(item.value)) if spec["type"] == "int" else str(item.value)
            row = db.query(TextAuditConfig).filter_by(
                key=item.key, report_type=canonical,
            ).first()
            if row is None:
                row = TextAuditConfig(
                    id=uuid.uuid4(), key=item.key, value=stored, report_type=canonical,
                )
                db.add(row)
                new_rev = svc.bump_and_log_change(
                    db, operator_id=current_user.id, reason=reason,
                    table_name="text_audit_config", record_id=str(row.id),
                    action="create", old=None,
                    new={"key": item.key, "value": stored, "report_type": canonical},
                    changed_fields=None,
                )
            else:
                old_value = row.value
                row.value = stored
                new_rev = svc.bump_and_log_change(
                    db, operator_id=current_user.id, reason=reason,
                    table_name="text_audit_config", record_id=str(row.id),
                    action="update",
                    old={"key": item.key, "value": old_value},
                    new={"key": item.key, "value": stored},
                    changed_fields={"value": {"old": old_value, "new": stored}},
                    record=row, expected_record_version=item.expected_version,
                )
    except svc.ConflictError as e:
        db.rollback()
        raise _err(409, "VERSION_CONFLICT", str(e))
    except IntegrityError:
        db.rollback()
        raise _err(409, "VERSION_CONFLICT", "并发写入冲突，请重试")

    _commit_broadcast_invalidate(db, new_rev)
    rows = (
        db.query(TextAuditConfig)
        .filter(TextAuditConfig.report_type.in_(_report_types_for_read(canonical)))
        .order_by(TextAuditConfig.key, TextAuditConfig.report_type)
        .all()
    )
    return ExecParamListOut(report_type=canonical, items=[_exec_out(r) for r in rows])


@router.delete("/exec-params/{key}")
async def delete_exec_param(
    key: str,
    report_type: str | None = Query(None),
    reason: str | None = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """删除执行参数类型覆盖行（恢复继承全局/内置值）。

    report_type 必须为非空类型作用域（strict normalize）；全局行不可删
    （全局行删除会让该 key 静默回落内置默认，风险不对等，故不开放）。
    """
    reason = _require_reason(reason)
    if key not in EXEC_PARAM_SPECS:
        raise _err(
            400, "UNKNOWN_EXEC_KEY",
            f"未知执行参数 {key!r}，允许值：{sorted(EXEC_PARAM_SPECS)}",
        )
    canonical = _normalize_strict(report_type)
    if canonical == "":
        raise _err(
            400, "GLOBAL_ROW_DELETE_FORBIDDEN",
            "仅可删除类型覆盖行，report_type 必须指定具体报告类型",
        )

    row = db.query(TextAuditConfig).filter_by(key=key, report_type=canonical).first()
    if row is None:
        raise _err(404, "NOT_FOUND", f"参数 {key!r}（{canonical}）不存在类型覆盖行")

    # 删除后该 key 回落全局/内置层：预演重算本作用域生效值，若联动不变量
    # 将被打破则拒绝（与 PUT 跨作用域校验共用 _scoped_exec_values）。
    scoped = _scoped_exec_values(db, canonical, exclude_key=key)
    violation = _linkage_violation(
        scoped, f"删除覆盖行 {key!r}（{canonical}）后该作用域将违反约束"
    )
    if violation is not None:
        raise violation

    old = {"key": key, "value": row.value, "report_type": canonical}
    db.delete(row)
    new_rev = svc.bump_and_log_change(
        db, operator_id=current_user.id, reason=reason,
        table_name="text_audit_config", record_id=str(row.id),
        action="delete", old=old, new=None, changed_fields=None,
    )
    _commit_broadcast_invalidate(db, new_rev)
    return {"success": True, "key": key, "report_type": canonical}


# ============================================================
# 预览 / reload
# ============================================================


@router.get("/preview-prompt", response_model=PreviewOut)
async def preview_prompt(
    report_type: str | None = Query(None),
    section_id: str = Query("sec1"),
    current_user: User = Depends(require_role("auditor")),
):
    """预览章节审核 prompt：与运行时同一组装器，仅使用已保存配置 + 占位常量。"""
    if section_id not in SECTION_CODES:
        raise _err(
            400, "UNKNOWN_SECTION_ID",
            f"未知 section_id {section_id!r}，允许值：{sorted(SECTION_CODES)}",
        )
    canonical = svc.normalize_report_type(report_type, strict=False)
    snapshot = svc.get_snapshot(canonical)
    prompt = build_section_prompt(
        snapshot, section_id, PREVIEW_SECTION_TITLE, PREVIEW_SECTION_TEXT
    )
    return PreviewOut(
        prompt=prompt, report_type=canonical,
        section_id=section_id, revision=snapshot.revision,
    )


@router.post("/reload", response_model=ReloadOut)
async def reload_config(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """主动刷新：本进程缓存失效 + 广播当前 revision；不改配置、不 bump、不写审计。"""
    revision = get_current_ruleset_revision(db)
    svc.invalidate()
    ok = broadcast_reload(revision)
    if not ok:
        logger.warning("reload 广播失败（revision=%s），worker 依赖轮询兜底", revision)
    return ReloadOut(reloaded=True, revision=revision, broadcast_ok=ok)
