"""通道 C（文字 AI 审核）配置服务 —— 快照构建、进程内缓存、变更写助手。

职责：
- normalize_report_type：报告类型别名归一（spec §3.6）。
- get_snapshot(report_type)：从 text_audit_rule / text_audit_prompt_segment /
  text_audit_config 三张表按 spec §3.5 合并规则构建 TextAuditSnapshot。
- 进程内缓存（方案 a）：{canonical_report_type: (revision, snapshot)}。
  缓存命中即直接返回，不查库——信任 reload 链路会调 invalidate()；
  缓存的 revision 是构建时从 ruleset_revision 读到的值，供 get_cached_revision 诊断。
- 兜底：加载抛异常或合并后维度为空 → get_builtin_snapshot() + warning 日志；
  兜底结果不写缓存（下次调用重试查库，且避免缓存 key 与 snapshot.report_type 不符）。

写助手 bump_and_log_change 供 Task 4 路由在已开启的事务内使用：
行级乐观锁（可选，helper 内带 FOR UPDATE 重查行后校验版本，避免 TOCTOU）
+ ConfigChangeLog（revision_before/after）+ 递增全局修订号。
调用方负责 commit，随后 broadcast_reload。
"""

from __future__ import annotations

import logging
import math
import uuid
from types import MappingProxyType

from sqlalchemy.orm import Session

from app.core.database import SessionLocal
from app.models.models import (
    ConfigChangeLog,
    TextAuditConfig,
    TextAuditPromptSegment,
    TextAuditRule,
)
from app.services.prompt_assembler import (
    BannedWordItem,
    DimensionItem,
    SectionRequirementItem,
    TextAuditSnapshot,
)
from app.services.rule_version_service import (
    _increment_ruleset_revision,
    get_current_ruleset_revision,
)

logger = logging.getLogger(__name__)

_CANONICAL_REPORT_TYPES = frozenset({"", "annual", "semi", "quarterly"})

# ---- normalize_report_type（spec §3.6） ----

_QUARTERLY_ALIASES_CN = frozenset({"季报", "一季报", "二季报", "三季报", "四季报"})
_QUARTERLY_ALIASES_EN = frozenset({"quarterly", "q1", "q2", "q3", "q4"})


def normalize_report_type(raw: str | None, *, strict: bool = False) -> str:
    """报告类型归一：英文 token 大小写不敏感，先 strip 空白。

    None/''/'global'/'default' → ''；annual/年报 → 'annual'；
    semi/中报/半年报 → 'semi'；quarterly/季报/一~四季报/q1-q4 → 'quarterly'。
    其他：strict=True 抛 ValueError；strict=False 记 warning 并返回 ''。
    """
    if raw is None:
        return ""
    text = raw.strip()
    if not text:
        return ""
    low = text.lower()
    if low in ("global", "default"):
        return ""
    if low == "annual" or text == "年报":
        return "annual"
    if low == "semi" or text in ("中报", "半年报"):
        return "semi"
    if low in _QUARTERLY_ALIASES_EN or text in _QUARTERLY_ALIASES_CN:
        return "quarterly"
    if strict:
        raise ValueError(f"未知报告类型: {raw!r}")
    logger.warning("未知报告类型 %r，按全局配置处理", raw)
    return ""


# ---- 内置快照（与 Task 1 迁移 seed 附录 A 完全一致，revision=0） ----

_BUILTIN_EXEC_PARAMS: dict[str, float | int] = {
    "confidence_downgrade_threshold": 0.6,
    "section_max_chars": 6000,
    "section_timeout_sec": 120,
    "llm_call_timeout_sec": 60,
    "section_max_retries": 1,
    "cross_check_max_sections": 10,
    "cross_check_excerpt_chars": 500,
}

# exec_params 类型白名单：float 仅此一个，其余按 int 解析
_EXEC_PARAM_FLOAT_KEYS = frozenset({"confidence_downgrade_threshold"})


def get_builtin_snapshot() -> TextAuditSnapshot:
    """内置默认快照 —— 内容等同于附录 A seed，revision=0，report_type=''。"""
    dimensions = (
        DimensionItem("disclosure_completeness", "法定披露完整性",
                      "检查是否遗漏法律法规要求的必须披露事项", "danger", 1),
        DimensionItem("text_compliance", "文字表述合规性",
                      "检查是否使用了禁用词、绝对化表述或不当用语", "warning", 2),
        DimensionItem("risk_disclosure", "风险提示充分性",
                      "检查风险提示是否覆盖要求的风险类别", "warning", 3),
        DimensionItem("format_norm", "格式规范性",
                      "检查标题层级、编号连续性、标点使用等格式问题", "info", 4),
        DimensionItem("semantic_consistency", "语义一致性",
                      "检查不同章节对同一事项的描述是否存在矛盾", "warning", 5),
    )
    section_requirements = (
        SectionRequirementItem("sec1", "重要提示章节",
                               "必须包含基金经理承诺、投资有风险提示", 1),
        SectionRequirementItem("sec2", "基金简介章节",
                               "必须完整披露基金基本信息", 2),
        SectionRequirementItem("sec3", "主要财务指标/净值表现章节",
                               "数据必须有文字说明", 3),
        SectionRequirementItem("sec4", "管理人报告章节",
                               "必须包含公平交易专项说明", 4),
        SectionRequirementItem("sec5", "投资组合报告章节",
                               "必须披露前十大重仓股、行业分布", 5),
        SectionRequirementItem("sec6", "开放式基金份额变动章节",
                               "必须说明份额变动原因", 6),
        SectionRequirementItem("sec7", "其他重要信息",
                               "披露影响投资者决策的其他重要事项及其说明", 7),
    )
    banned_words = (
        BannedWordItem("保证", "保证",
                       "绝对化收益承诺用语，基金宣传推介与定期报告中禁止使用", 1),
        BannedWordItem("稳赚", "稳赚",
                       "绝对化收益承诺用语，暗示保本保收益，禁止使用", 2),
    )
    prompt_segments = {
        ("role_instruction", ""): (
            "你是一名基金定期报告文字审核专家。请对以下章节文本进行审核，"
            "检查以下维度的问题："
        ),
        ("cross_check_instruction", ""): (
            "你是基金定期报告审核专家。请检查以下不同章节之间是否存在表述矛盾或不一致。"
        ),
    }
    return TextAuditSnapshot(
        report_type="",
        revision=0,
        dimensions=dimensions,
        section_requirements=section_requirements,
        banned_words=banned_words,
        prompt_segments=MappingProxyType(prompt_segments),
        exec_params=MappingProxyType(dict(_BUILTIN_EXEC_PARAMS)),
    )


# ---- 进程内缓存（方案 a：缓存命中即返回，信任 invalidate） ----

_snapshot_cache: dict[str, tuple[int, TextAuditSnapshot]] = {}


def invalidate() -> None:
    """清空本进程全部快照缓存（worker 收到 reload 时调用）。"""
    _snapshot_cache.clear()


def get_cached_revision() -> int | None:
    """缓存中快照构建时读到的 ruleset_revision；缓存为空返回 None。"""
    if not _snapshot_cache:
        return None
    return next(iter(_snapshot_cache.values()))[0]


def get_snapshot(report_type: str) -> TextAuditSnapshot:
    """获取指定报告类型的审核快照（进程内缓存，命中即返回，不查库）。

    入参假定已是 canonical；非 canonical 值按 strict=False 防御性归一。
    缓存未命中时查库构建并缓存；加载失败或合并后维度为空时兜底内置快照
    （兜底结果不写缓存，下次调用重试查库）。
    """
    canonical = report_type
    if canonical not in _CANONICAL_REPORT_TYPES:
        canonical = normalize_report_type(report_type, strict=False)

    cached = _snapshot_cache.get(canonical)
    if cached is not None:
        return cached[1]

    try:
        snapshot = _load_snapshot(canonical)
    except Exception:
        logger.warning(
            "加载文字审核配置失败（report_type=%r），兜底内置快照",
            canonical, exc_info=True,
        )
        return get_builtin_snapshot()

    if snapshot is None:
        return get_builtin_snapshot()

    _snapshot_cache[canonical] = (snapshot.revision, snapshot)
    return snapshot


def _load_snapshot(canonical: str) -> TextAuditSnapshot | None:
    """查库 + 合并构建快照（每次调用新建会话）。维度为空返回 None（兜底）。"""
    db = SessionLocal()
    try:
        return _build_snapshot(db, canonical)
    finally:
        db.close()


def _build_snapshot(db: Session, canonical: str) -> TextAuditSnapshot | None:
    """按 spec §3.5 合并规则构建快照：同 code/key 类型行优先；类型行
    enabled=False 压掉全局行（该条目不进快照）。

    合并后维度为空时返回 None，由 get_snapshot 兜底内置快照（不写缓存）。
    """
    revision = get_current_ruleset_revision(db)
    report_types = ("",) if canonical == "" else ("", canonical)

    rules = (
        db.query(TextAuditRule)
        .filter(TextAuditRule.report_type.in_(report_types))
        .all()
    )
    dimensions, section_requirements, banned_words = _merge_rules(rules, canonical)

    if not dimensions:
        logger.warning(
            "文字审核维度合并结果为空（report_type=%r），兜底内置快照", canonical
        )
        return None

    segments = (
        db.query(TextAuditPromptSegment)
        .filter(TextAuditPromptSegment.report_type.in_(report_types))
        .all()
    )
    prompt_segments = _merge_segments(segments, canonical)

    configs = (
        db.query(TextAuditConfig)
        .filter(TextAuditConfig.report_type.in_(report_types))
        .all()
    )
    exec_params = _merge_exec_params(configs, canonical)

    return TextAuditSnapshot(
        report_type=canonical,
        revision=revision,
        dimensions=dimensions,
        section_requirements=section_requirements,
        banned_words=banned_words,
        prompt_segments=MappingProxyType(prompt_segments),
        exec_params=MappingProxyType(exec_params),
    )


def _pick(rows, canonical: str, key_fn):
    """对 (key → row) 分组应用覆盖规则：类型行优先且可压制全局行。

    类型行无论 enabled 与否都覆盖同 key 全局行；产出仅含最终 enabled 的行。
    """
    merged: dict = {}
    for row in rows:
        key = key_fn(row)
        if row.report_type == canonical and canonical != "":
            merged[key] = row
        elif key not in merged:
            merged[key] = row
    return {k: r for k, r in merged.items() if r.enabled}


def _merge_rules(rules: list[TextAuditRule], canonical: str):
    picked = _pick(rules, canonical, lambda r: (r.rule_type, r.code))

    dims, sections, words = [], [], []
    for row in picked.values():
        if row.rule_type == "dimension":
            dims.append(DimensionItem(
                code=row.code, name=row.name, content=row.content,
                severity=row.default_severity, sort_order=row.sort_order,
            ))
        elif row.rule_type == "section_requirement":
            sections.append(SectionRequirementItem(
                code=row.code, name=row.name, content=row.content,
                sort_order=row.sort_order,
            ))
        elif row.rule_type == "banned_word":
            words.append(BannedWordItem(
                code=row.code, name=row.name, content=row.content,
                sort_order=row.sort_order,
            ))
    key_fn = lambda item: (item.sort_order, item.code)  # noqa: E731
    return (
        tuple(sorted(dims, key=key_fn)),
        tuple(sorted(sections, key=key_fn)),
        tuple(sorted(words, key=key_fn)),
    )


def _merge_segments(segments: list[TextAuditPromptSegment], canonical: str) -> dict[tuple[str, str], str]:
    picked = _pick(segments, canonical, lambda s: (s.segment_key, s.dimension_code))
    return {key: row.template_text for key, row in picked.items()}


def _parse_exec_param(key: str, raw: str) -> float | int | None:
    """解析 exec_param 配置值；非法返回 None（由调用方记 warning 并回落内置默认）。

    非法判定（读路径防御；范围校验归 Task 4 API 层）：
    - 解析失败（如 int key 收到 "8000.0"）
    - float 非有限值（nan/inf）
    - 负数（所有参数语义上均为非负）
    """
    try:
        value: float | int = (
            float(raw) if key in _EXEC_PARAM_FLOAT_KEYS else int(raw)
        )
    except (TypeError, ValueError):
        return None
    if isinstance(value, float) and not math.isfinite(value):
        return None
    if value < 0:
        return None
    return value


def _merge_exec_params(configs: list[TextAuditConfig], canonical: str) -> dict[str, float | int]:
    # config 表无 enabled 字段：类型行存在即覆盖，全局行兜底内置默认值
    by_key: dict[str, TextAuditConfig] = {}
    for row in configs:
        if row.key not in _BUILTIN_EXEC_PARAMS:
            continue
        if row.report_type == canonical and canonical != "":
            by_key[row.key] = row
        elif row.key not in by_key:
            by_key[row.key] = row

    params: dict[str, float | int] = dict(_BUILTIN_EXEC_PARAMS)
    for key, row in by_key.items():
        value = _parse_exec_param(key, row.value)
        if value is None:
            logger.warning(
                "exec_param %r 值 %r 非法，回落内置默认值 %r",
                key, row.value, _BUILTIN_EXEC_PARAMS[key],
            )
            continue
        params[key] = value
    return params


# ---- 变更写助手（Task 4 路由在已开启事务内调用） ----


class ConflictError(Exception):
    """行级乐观锁冲突（expected_record_version 与当前 version 不一致）。

    Task 4 路由捕获后转 HTTP 409。
    """


def bump_and_log_change(
    db: Session,
    *,
    operator_id: uuid.UUID,
    reason: str | None,
    table_name: str,
    record_id: str,
    action: str,
    old: dict | None,
    new: dict | None,
    changed_fields: dict | None,
    record=None,
    expected_record_version: int | None = None,
) -> int:
    """在调用方已开启的事务内：乐观锁校验 + 写 ConfigChangeLog + 递增全局修订号。

    调用时序：调用方加载行 → **先应用业务字段修改** → 调本 helper 校验版本
    → commit。若提供 record（ORM 行）：helper 带 FOR UPDATE **标量重查**该行
    当前 version（只读 version 列，不触碰 identity map，调用方未 flush 的
    字段修改不受影响）：
    - 行被并发删除（重查为空）→ raise ConflictError（Task 4 转 409）；
    - expected_record_version 非 None 且与 DB 当前 version 不匹配
      → raise ConflictError；
    - 校验通过（或 expected_record_version 为 None）→
      record.version = 当前 DB version + 1，与业务字段同一次 UPDATE 落库
      （即"传 record 即递增"，是否提供 expected 只决定是否做版本比对）。
    - revision_before = 当前 ruleset_revision，revision_after = 递增后的值。
    - change_type 固定 'explicit'；old_value/new_value 由调用方提供（diff 语义）。
    返回新 revision。调用方负责 commit，随后 broadcast_reload。
    """
    if record is not None:
        current_version = (
            db.query(type(record).version)
            .filter(type(record).id == record.id)
            .with_for_update()
            .scalar()
        )
        if current_version is None:
            raise ConflictError(f"{table_name}/{record_id} 记录不存在（可能被并发删除）")
        if expected_record_version is not None and current_version != expected_record_version:
            raise ConflictError(
                f"{table_name}/{record_id} 版本冲突: "
                f"expected={expected_record_version} actual={current_version}"
            )
        record.version = current_version + 1

    revision_before = get_current_ruleset_revision(db)
    revision_after = _increment_ruleset_revision(db, operator_id, reason or f"{table_name} {action}")

    db.add(ConfigChangeLog(
        table_name=table_name,
        record_id=str(record_id),
        action=action,
        change_type="explicit",
        changed_fields=changed_fields,
        old_value=old,
        new_value=new,
        operator_id=operator_id,
        reason=reason,
        revision_before=revision_before,
        revision_after=revision_after,
    ))
    db.flush()
    return revision_after
