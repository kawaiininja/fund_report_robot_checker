"""审文机器人 · 通道 L 工具编排（Task 10）

职责边界（锁定）：
- 本模块只做参数装配、权限检查与事件转发；filter/discover 的 LLM 循环永远在
  channel_l_runtime / channel_l_worker，本模块绝不复制。
- SSE 保持单向 server→client：不新增交互式事件类型。确认协议经 chunk 预览
  + 用户下一条消息完成；pending 提案以「会话最新一批 assistant 消息携带的
  机器可读标记（HTML 注释，base64url(JSON)，TTL 300s）」为权威来源 ——
  多进程（多 uvicorn worker）部署下提案随 robot_chat_message 行跨进程共享；
  进程内字典仅为快路径缓存，DB 派生状态永远为准。
- 跨进程进度：worker 写 progress JSONB，本模块（API 进程）只能轮询
  audit_skill_run 行 —— 2s 间隔、变更才推、终态即停、10 分钟封顶、
  连续 3 次读失败停轮询；每次轮询用短生命周期会话。无 LISTEN/NOTIFY，
  无 Redis pub/sub。
- 既有事件（session/thinking/chunk/done）语义不变；thinking 只覆盖轻量步骤，
  绝不替代结构化 channel_l_* 事件。
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
import uuid as uuid_mod
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import AsyncIterator

from fastapi import HTTPException

from ..core.data_access import require_report_access
from ..core.database import SessionLocal
from ..core.rbac import ROLE_HIERARCHY
from ..models.models import (
    AuditIssue,
    AuditSkill,
    AuditSkillRun,
    Report,
    RobotChatMessage,
)
from . import channel_l_runtime as rt
from . import channel_l_skills as skills_svc
from . import issue_triage_service
from . import robot_service

logger = logging.getLogger(__name__)

# ---- 轮询与确认协议参数（锁定值）----
_POLL_INTERVAL_SEC = 2.0
_POLL_MAX_SEC = 600.0  # 单条 SSE 连接轮询封顶 10 分钟
_MAX_CONSECUTIVE_POLL_FAILURES = 3
_PENDING_TTL_SEC = 300.0  # 确认提案 5 分钟有效
_QUEUED_STALE_SEC = 30.0  # queued 无人认领阈值（单测 monkeypatch）

_MSG_QUEUED_STALE = (
    "通道 L 任务长时间未被 worker 认领。请启动独立 worker："
    "cd backend && python -m app.workers.channel_l_worker"
)
_MSG_QUEUED_BUSY = "前方有通道 L 任务执行中，请稍候"
_MSG_POLL_TIMEOUT = "任务仍在执行，请稍后查询"
_MSG_POLL_FAILURES = "进度查询失败，请稍后通过通道 L 运行列表查看"

_TERMINAL_STATUSES = ("succeeded", "partial", "failed", "cancelled")
_STATUS_LABELS = {
    "queued": "排队中",
    "running": "运行中",
    "succeeded": "已完成",
    "partial": "部分完成",
    "failed": "失败",
    "cancelled": "已取消",
}
_MODE_LABELS = {"filter": "复核（filter）", "discover": "新问题发现（discover）"}

_RUN_ID_RE = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)


# ---------------------------------------------------------------------------
# 意图启发式（关键词层；细分意图在确认协议之后判定）
# ---------------------------------------------------------------------------

_CANCEL_MARKERS = ("取消", "停止", "终止")
_GET_MARKERS = ("状态", "进度", "结果", "跑得怎么样", "跑完", "完成了吗", "好了吗", "完了吗", "如何了")
_LIST_MARKERS = ("有哪些", "哪些技能", "技能列表", "列出", "列表")
_EXPLAIN_MARKERS = (
    "是什么", "什么是", "什么意思", "介绍", "原理", "怎么回事",
    "如何工作", "怎么工作", "怎么用", "如何用", "如何使用", "哪里看", "怎么看", "在哪看",
)
_START_MARKERS = (
    "复核", "复审", "审一遍", "审一下", "过一遍", "跑一遍", "跑一下",
    "启动", "开始", "执行", "发现新问题", "再找找", "找找还有", "挖掘",
)

# 确认 / 否定：整词匹配（归一化 + 去标点），避免「好的，那先不用了」误判为肯定
_AFFIRMATIVE_WORDS = frozenset({
    "是", "是的", "确认", "确认一下", "开始", "开始吧", "好的", "好的呢", "好", "好哒",
    "可以", "可以啊", "行", "嗯", "嗯嗯", "没问题", "同意", "执行",
    "ok", "okay", "yes", "y", "go",
})
_DENIAL_WORDS = frozenset({
    "不", "不用", "不需要", "不要", "不了", "取消", "算了", "否", "先不", "先不用",
    "别", "暂不", "no",
})


# 否定前置守卫：「不用复核了」类表述不得落入 start（否定优先于启动关键词）。
# 特意不含单字「别」——「识别/级别/个别」等常见词会造成误判。
_NEGATION_MARKERS = ("不用", "不需要", "不要", "不必", "无需", "先不", "暂不", "算了")


def _normalize(text: str) -> str:
    return re.sub(r"\s+", "", (text or "").lower())


def looks_like_channel_l_intent(message: str) -> bool:
    """路由层启发式入口（robot.py 在 session 事件后调用）。"""
    return robot_service.is_channel_l_intent(message)


def _reply_word(message: str) -> str:
    """归一化确认/否定回复：去空白小写 → 去标点 → 去句末语气词（了/呢/吧/啊）。"""
    text = _normalize(message).strip("。！？!?~～,，. ")
    return text.rstrip("了呢吧啊")


def _is_affirmative(message: str) -> bool:
    return _reply_word(message) in _AFFIRMATIVE_WORDS


def _is_denial(message: str) -> bool:
    return _reply_word(message) in _DENIAL_WORDS


def _classify(text: str) -> str:
    """通道 L 路径内的意图细分；默认值永远是 explain（解释永不启动运行）。"""
    if any(m in text for m in _CANCEL_MARKERS):
        return "cancel"
    if looks_like_run_detail_query(text):
        return "detail"
    if any(m in text for m in _GET_MARKERS):
        return "get"
    if any(m in text for m in _LIST_MARKERS):
        return "list"
    if any(m in text for m in _EXPLAIN_MARKERS):
        return "explain"
    if any(m in text for m in _NEGATION_MARKERS):
        return "explain"
    if any(m in text for m in _START_MARKERS):
        return "start"
    return "explain"


# ---------------------------------------------------------------------------
# 待确认提案（权威来源：会话最新一批 assistant 消息携带的提案标记；
# 进程内 _PENDING 仅为快路径缓存，多进程部署下以 DB 派生状态为准）
# ---------------------------------------------------------------------------


@dataclass
class _PendingProposal:
    session_id: str
    user_id: str | None
    skill_id: str
    skill_slug: str
    skill_name: str
    mode: str
    report_id: str
    ts: float  # time.time() epoch 秒（跨进程统一的 TTL 基准）


_PENDING: dict[str, _PendingProposal] = {}
_PENDING_MAX_SIZE = 1000  # 进程内缓存上限（防御性；正常每会话至多 1 条）

# 提案标记：assistant 预览消息落库时追加在内容尾部。格式为 HTML 注释包裹的
# base64url(JSON) —— base64 字母表不含 `--`/`<`/`>`，技能名等任意文本都不可能
# 破坏注释边界；marked 透传 HTML 注释、DOMPurify 默认剥除、浏览器不渲染注释节点，
# 三重保证下用户不可见。标记只写入持久化内容，绝不进入 SSE chunk 流。
# 提案标记本体；识别提案仅在「内容尾部」锚定（我方落库永远追加在末尾），
# 剥除则不锚定（清理 LLM 上下文/历史输出时，中途被复述的标记一并去除）。
_PROPOSAL_MARKER_BODY = r"<!--channel-l-proposal:([A-Za-z0-9_\-=]+)-->"
_PROPOSAL_MARKER_RE = re.compile(r"\n?" + _PROPOSAL_MARKER_BODY + r"\s*$")
_PROPOSAL_MARKER_ANYWHERE_RE = re.compile(r"\s*" + _PROPOSAL_MARKER_BODY)

# 提案派生查询上限：一轮对话只写 1 条 assistant 行，同秒时间戳的并列批大小受
# 顺序 HTTP 往返约束（预览 + 紧随的回复，实际 ≤ 3）；5 已留足余量，避免全表扫。
_PENDING_LOOKUP_LIMIT = 5


def strip_proposal_marker(content: str) -> str:
    """剔除内容中的提案标记（对 LLM 上下文与历史 API 输出不可见）。"""
    return _PROPOSAL_MARKER_ANYWHERE_RE.sub("", content or "")


def _encode_proposal_marker(proposal: _PendingProposal) -> str:
    payload = {
        "skill_id": proposal.skill_id,
        "skill_slug": proposal.skill_slug,
        "skill_name": proposal.skill_name,
        "mode": proposal.mode,
        "report_id": proposal.report_id,
        "user_id": proposal.user_id,
        "ts": proposal.ts,
    }
    raw = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return f"\n<!--channel-l-proposal:{base64.urlsafe_b64encode(raw).decode('ascii')}-->"


def _decode_proposal_marker(content: str) -> dict | None:
    match = _PROPOSAL_MARKER_RE.search(content or "")
    if match is None:
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(match.group(1)).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict) or not payload.get("skill_id") or not payload.get("report_id"):
        return None
    return payload


def _load_pending_from_history(db, session_id: str) -> _PendingProposal | None:
    """从持久化聊天记录派生待确认提案（跨进程权威来源）。

    取会话最新一批 assistant 消息（created_at 并列最大值的全部行；SQLite 秒级
    精度下预览与后续回复可能同秒）：全部携带同一有效标记才算挂起——任一条无
    标记即视为已被后续回复作废。读库失败/无标记/过期一律返回 None，
    宁可丢提案也绝不误启动。
    """
    try:
        rows = (
            db.query(RobotChatMessage.content, RobotChatMessage.created_at)
            .filter(
                RobotChatMessage.session_id == session_id,
                RobotChatMessage.role == "assistant",
            )
            .order_by(RobotChatMessage.created_at.desc())
            .limit(_PENDING_LOOKUP_LIMIT)  # 只需最新一批并列行；绝不全量扫历史
            .all()
        )
    except Exception:
        logger.warning("[ChannelL] 读取会话提案标记失败 session_id=%s", session_id, exc_info=True)
        return None
    if not rows:
        return None
    latest_ts = rows[0].created_at
    payload = None
    for content, ts in rows:
        if ts != latest_ts:
            break
        payload = _decode_proposal_marker(content)
        if payload is None:
            return None
    if payload is None:
        return None
    try:
        ts = float(payload.get("ts") or 0)
    except (TypeError, ValueError):
        return None
    if time.time() - ts > _PENDING_TTL_SEC:
        return None
    return _PendingProposal(
        session_id=session_id,
        user_id=payload.get("user_id"),
        skill_id=str(payload["skill_id"]),
        skill_slug=str(payload.get("skill_slug") or ""),
        skill_name=str(payload.get("skill_name") or ""),
        mode=str(payload.get("mode") or "filter"),
        report_id=str(payload["report_id"]),
        ts=ts,
    )


def _get_pending(
    session_id: str, user_id: str | None = None, db=None
) -> _PendingProposal | None:
    """取待确认提案。传入 db 时以持久化标记为准（多进程安全），并据此回暖/清理
    进程内缓存；无 db 时退化为进程内缓存（仅供无会话上下文的调用方）。"""
    if db is not None:
        proposal = _load_pending_from_history(db, session_id)
        if proposal is None:
            _PENDING.pop(session_id, None)  # DB 为准：无标记/已过期 → 清掉陈旧缓存
            return None
        _PENDING[session_id] = proposal  # 回暖快路径缓存
    else:
        proposal = _PENDING.get(session_id)
        if proposal is None:
            return None
        if time.time() - proposal.ts > _PENDING_TTL_SEC:
            _PENDING.pop(session_id, None)
            return None
    if (
        user_id is not None
        and proposal.user_id is not None
        and str(proposal.user_id) != str(user_id)
    ):
        return None
    return proposal


def has_pending_confirmation(session_id: str, user_id: str | None = None) -> bool:
    db = SessionLocal()
    try:
        return _get_pending(session_id, user_id, db=db) is not None
    finally:
        db.close()


def is_confirmation_reply(session_id: str, message: str, user_id: str | None = None) -> bool:
    """路由层用：有待确认提案且本条消息是明确的肯定/否定回复。"""
    db = SessionLocal()
    try:
        if _get_pending(session_id, user_id, db=db) is None:
            return False
    finally:
        db.close()
    return _is_affirmative(message) or _is_denial(message)


def _set_pending(proposal: _PendingProposal) -> None:
    # 写入时顺带清扫，进程内缓存绝无界增长：过期条目（epoch ts + TTL）即时移除；
    # 仍达上限则按 ts 逐出最旧（正常流程每会话至多 1 条，上限纯防御）。
    now = time.time()
    for sid, entry in list(_PENDING.items()):
        if now - entry.ts > _PENDING_TTL_SEC:
            _PENDING.pop(sid, None)
    while len(_PENDING) >= _PENDING_MAX_SIZE:
        oldest = min(_PENDING, key=lambda k: _PENDING[k].ts)
        _PENDING.pop(oldest, None)
    _PENDING[proposal.session_id] = proposal


def _clear_pending(session_id: str) -> None:
    _PENDING.pop(session_id, None)


# ---------------------------------------------------------------------------
# 诊断上下文标记（问题排查追问路由；与提案标记同持久化模式，DB 为权威来源）
# ---------------------------------------------------------------------------

_TRIAGE_MARKER_RE = re.compile(r"<!--issue-triage:([A-Za-z0-9_\-=]+)-->")
_TRIAGE_MARKER_ANYWHERE_RE = re.compile(r"\n?<!--issue-triage:[A-Za-z0-9_\-=]+-->")
# 追问路由是只读轻操作，TTL 宽于提案确认（24h）
_TRIAGE_TTL_SEC = 86400

_TRIAGE_INTENT_MARKERS = ("排查", "为什么报", "为什么会报", "为何会报", "根因", "定位一下", "定位下")


def looks_like_triage_intent(message: str) -> bool:
    """诊断意图启发式。单词标记 + 组合规则（防劫持）：

    - 「分析/定位」单独出现太宽（会劫持 data_query「分析审核质量」、原文定位类
      「定位这段文字」），须与「问题」共现才命中（对齐 spec §3.1 的示例
      「分析一下这个问题」「定位」）。
    """
    text = _normalize(message)
    if any(m in text for m in _TRIAGE_INTENT_MARKERS):
        return True
    return (("分析" in text) or ("定位" in text)) and "问题" in text


def strip_internal_markers(content: str) -> str:
    """剔除全部内部标记（提案 + 诊断 + 运行），供 LLM 上下文与历史 API 输出使用。"""
    stripped = _TRIAGE_MARKER_ANYWHERE_RE.sub("", strip_proposal_marker(content or ""))
    return _CHANNEL_L_RUN_MARKER_ANYWHERE_RE.sub("", stripped)


def _encode_triage_marker(payload: dict) -> str:
    raw = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return f"\n<!--issue-triage:{base64.urlsafe_b64encode(raw).decode('ascii')}-->"


def encode_triage_context_marker(issue_id: str, report_id: str | None, user_id) -> str:
    return _encode_triage_marker({
        "kind": "triage", "issue_id": issue_id, "report_id": report_id,
        "user_id": str(user_id) if user_id is not None else None, "ts": time.time(),
    })


def encode_triage_selection_marker(issue_ids: list[str], report_id: str | None, user_id) -> str:
    return _encode_triage_marker({
        "kind": "triage-select", "issue_ids": issue_ids, "report_id": report_id,
        "user_id": str(user_id) if user_id is not None else None, "ts": time.time(),
    })


def _decode_triage_marker(content: str) -> dict | None:
    match = _TRIAGE_MARKER_RE.search(content or "")
    if match is None:
        return None
    try:
        payload = json.loads(base64.urlsafe_b64decode(match.group(1)).decode("utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict) or payload.get("kind") not in {"triage", "triage-select"}:
        return None
    if payload["kind"] == "triage" and not payload.get("issue_id"):
        return None
    if payload["kind"] == "triage-select" and not payload.get("issue_ids"):
        return None
    return payload


def get_active_triage(session_id: str, user_id: str | None = None, db=None) -> dict | None:
    """从会话最新一批 assistant 消息派生活动诊断标记（规则同 _load_pending_from_history：
    并列最新批次全部携带同一有效标记才算活动；过期/缺标记/读库失败一律 None）。"""
    own_db = db is None
    if own_db:
        db = SessionLocal()
    try:
        rows = (
            db.query(RobotChatMessage.content, RobotChatMessage.created_at)
            .filter(
                RobotChatMessage.session_id == session_id,
                RobotChatMessage.role == "assistant",
            )
            .order_by(RobotChatMessage.created_at.desc())
            .limit(_PENDING_LOOKUP_LIMIT)
            .all()
        )
    except Exception:
        logger.warning("[Triage] 读取会话诊断标记失败 session_id=%s", session_id, exc_info=True)
        return None
    finally:
        if own_db:
            db.close()
    if not rows:
        return None
    latest_ts = rows[0].created_at
    payload = None
    for content, ts in rows:
        if ts != latest_ts:
            break
        payload = _decode_triage_marker(content)
        if payload is None:
            return None
    if payload is None:
        return None
    if user_id is not None and payload.get("user_id") not in (None, str(user_id)):
        return None
    try:
        ts = float(payload.get("ts") or 0)
    except (TypeError, ValueError):
        return None
    if time.time() - ts > _TRIAGE_TTL_SEC:
        return None
    return payload


def has_active_triage(session_id: str, user_id: str | None = None) -> bool:
    payload = get_active_triage(session_id, user_id)
    return payload is not None and payload.get("kind") == "triage"


def has_pending_triage_selection(session_id: str, user_id: str | None = None) -> bool:
    payload = get_active_triage(session_id, user_id)
    return payload is not None and payload.get("kind") == "triage-select"


# ---------------------------------------------------------------------------
# 运行上下文标记（复核明细追问路由；与诊断标记同持久化模式，DB 为权威来源）
# ---------------------------------------------------------------------------

_CHANNEL_L_RUN_MARKER_RE = re.compile(r"<!--channel-l-run:([0-9a-fA-F-]{36})-->")
_CHANNEL_L_RUN_MARKER_ANYWHERE_RE = re.compile(r"\n?<!--channel-l-run:[0-9a-fA-F-]{36}-->")

# 本轮刚跑到终态/刚查看过的运行（进程内快路径；落库标记为权威来源）。
# 值在 assistant 消息落库时消费（追加标记后即弹出），不长期驻留。
_TERMINAL_RUN: dict[str, str] = {}

# 明细追问启发式：结论词 + 追问词共现才命中（单「确认一下」「哪条」均不命中）
_DETAIL_VERDICT_WORDS = ("否决", "误报", "未复核", "确认")
_DETAIL_QUESTION_WORDS = ("哪", "具体", "明细", "清单", "是什么", "都是")

_VERDICT_LABELS = {"confirmed": "确认", "rejected": "否决", "unreviewed": "未复核", "error": "复核异常"}


def _encode_run_marker(run_id: str) -> str:
    return f"\n<!--channel-l-run:{run_id}-->"


def looks_like_run_detail_query(message: str) -> bool:
    """复核明细追问启发式（「否决的是哪条」「确认了哪些」「未复核的具体是哪些」）。"""
    text = _normalize(message)
    return any(v in text for v in _DETAIL_VERDICT_WORDS) and any(
        q in text for q in _DETAIL_QUESTION_WORDS
    )


def get_active_channel_l_run(session_id: str, user_id: str | None = None, db=None) -> str | None:
    """从会话最新一批 assistant 消息派生活动运行 id（规则同 get_active_triage：
    并列最新批次全部携带同一运行标记才算活动；缺标记/读库失败一律 None）。
    权限不在此校验（_flow_detail 走 _can_manage_run）。"""
    own_db = db is None
    if own_db:
        db = SessionLocal()
    try:
        rows = (
            db.query(RobotChatMessage.content, RobotChatMessage.created_at)
            .filter(
                RobotChatMessage.session_id == session_id,
                RobotChatMessage.role == "assistant",
            )
            .order_by(RobotChatMessage.created_at.desc())
            .limit(_PENDING_LOOKUP_LIMIT)
            .all()
        )
    except Exception:
        logger.warning("[ChannelL] 读取会话运行标记失败 session_id=%s", session_id, exc_info=True)
        return None
    finally:
        if own_db:
            db.close()
    if not rows:
        return None
    latest_ts = rows[0].created_at
    run_id = None
    for content, ts in rows:
        if ts != latest_ts:
            break
        m = _CHANNEL_L_RUN_MARKER_RE.search(content or "")
        if m is None:
            return None
        if run_id is not None and m.group(1) != run_id:
            return None
        run_id = m.group(1)
    return run_id


def has_active_channel_l_run(session_id: str, user_id: str | None = None) -> bool:
    return get_active_channel_l_run(session_id, user_id) is not None


# ---------------------------------------------------------------------------
# 小工具
# ---------------------------------------------------------------------------


def _sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


def _level(user) -> int:
    return ROLE_HIERARCHY.get(getattr(user, "role", "") or "", 0)


def _is_rule_admin(user) -> bool:
    return _level(user) >= ROLE_HIERARCHY["rule_admin"]


def _can_manage_run(run, user) -> bool:
    """get/cancel 权限（锁定）：触发者或 rule_admin+。"""
    if run.created_by is not None and str(run.created_by) == str(getattr(user, "id", None)):
        return True
    return _is_rule_admin(user)


def _report_label(db, report_id: str) -> str:
    report = db.query(Report).filter(Report.id == uuid_mod.UUID(str(report_id))).first()
    if report is None:
        return "当前报告"
    fund_name = report.fund.name if report.fund else "未知基金"
    return f"{fund_name} {report.report_type or '报告'}"


def _save_message(db, session_id: str, role: str, content: str, user_id) -> None:
    """消息落库失败不阻塞流（与 robot.py 既有口径一致）。"""
    try:
        db.add(RobotChatMessage(
            session_id=session_id, role=role, content=content, user_id=user_id,
        ))
        db.commit()
    except Exception:
        db.rollback()
        logger.warning("保存机器人消息失败 session_id=%s role=%s", session_id, role, exc_info=True)


def _resolve_skill(db, text: str) -> tuple[AuditSkill | None, list[AuditSkill]]:
    """按 技能名/slug → mode 提示（发现→discover，复核→filter）→ 默认 filter 技能 解析。

    返回 (技能或 None, 已发布技能列表)；多技能且无提示时返回 None 由调用方澄清。
    """
    skills = skills_svc.list_skills(db, status=None, include_all=False)
    for s in skills:
        if s.slug and s.slug.lower() in text:
            return s, skills
    for s in skills:
        if s.name and _normalize(s.name) in text:
            return s, skills

    if any(k in text for k in ("发现", "挖掘", "再找找", "找找还有")):
        wanted = "discover"
    elif any(k in text for k in ("复核", "复审", "过滤", "审一遍", "审一下", "过一遍")):
        wanted = "filter"
    else:
        wanted = None
    if wanted is not None:
        for s in skills:
            if s.mode == wanted and s.slug == rt._DEFAULT_FILTER_SKILL_SLUG:
                return s, skills
        for s in skills:
            if s.mode == wanted:
                return s, skills
    # 无提示：默认 filter 技能；否则唯一已发布技能；多个则澄清
    for s in skills:
        if s.slug == rt._DEFAULT_FILTER_SKILL_SLUG:
            return s, skills
    if len(skills) == 1:
        return skills[0], skills
    return None, skills


def _estimate_scope(db, skill: AuditSkill, report_id: str) -> str:
    """确认预览中的预计候选量（估算，不复制 filter/discover 循环逻辑）。"""
    if skill.mode == "discover":
        report = db.query(Report).filter(Report.id == uuid_mod.UUID(str(report_id))).first()
        sections = ((report.parsed_structure or {}).get("sections") or []) if report else []
        return f"全文章节（约 {len(sections)} 章）" if sections else "整份报告"
    count = (
        db.query(AuditIssue)
        .filter(AuditIssue.report_id == uuid_mod.UUID(str(report_id)))
        .count()
    )
    return f"{count} 条候选问题"


def _resolve_run(db, message: str, report_id: str | None, user_id) -> AuditSkillRun | None:
    """run_id 显式给出按 id 查；否则取本人触发（限定绑定报告）的最新运行。"""
    match = _RUN_ID_RE.search(message or "")
    if match:
        try:
            return db.get(AuditSkillRun, uuid_mod.UUID(match.group(0)))
        except ValueError:
            return None
    query = db.query(AuditSkillRun).filter(AuditSkillRun.created_by == user_id)
    if report_id:
        query = query.filter(AuditSkillRun.report_id == uuid_mod.UUID(str(report_id)))
    return query.order_by(AuditSkillRun.created_at.desc()).first()


def _summarize_terminal(run_id: str, status: str, summary: dict, mode: str) -> str:
    """channel_l_done 之后的自然语言总结（确定性，不经 LLM，避免数字漂移）。"""
    label = _STATUS_LABELS.get(status, status)
    lines = [f"通道 L 运行{label}（ID：{run_id}）。"]
    if mode == "discover":
        lines.append(
            f"候选 {summary.get('total_candidates', 0)} 条，"
            f"新增问题 {summary.get('new_issues', 0)} 条"
            + (f"，重复跳过 {summary.get('duplicate_count', 0)} 条。" if summary.get("duplicate_count") else "。")
        )
    else:
        lines.append(
            f"复核 {summary.get('reviewed_scope', summary.get('total', 0))} 条："
            f"确认 {summary.get('confirmed', 0)} 条、"
            f"否决 {summary.get('rejected', 0)} 条、"
            f"未复核 {summary.get('unreviewed', 0)} 条。"
        )
    if status == "failed":
        lines.append(f"失败原因：{summary.get('error_code') or '未知'}")
    return "\n".join(lines)


_EXPLAIN_REPLY = (
    "通道 L 是按需的 LLM 审核通道，有两种技能形态：\n"
    "- **复核（filter）**：对已检出的问题逐条做 LLM 二次判断——确认的问题保留并写入"
    "复核建议，被否决的问题不入库；\n"
    "- **发现（discover）**：通读报告章节，发现规则引擎未覆盖的新问题，经校验后追加落库。\n\n"
    "运行由独立 worker 异步执行，我可以帮你启动、查询进度或取消。"
    "在审核工作台绑定报告后，对我说「用通道 L 复核这份报告」即可开始。"
)


# ---------------------------------------------------------------------------
# 轮询（每次轮询用短生命周期会话；终态/封顶/连败/queued 诚实失败即停）
# ---------------------------------------------------------------------------


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _aware_utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


def _has_alive_ondemand_worker(db, now: datetime | None = None) -> bool:
    """台账中是否存在存活中的按需 worker 执行行（running + 未过期 lease）。"""
    now = now or _utc_now()
    row = (
        db.query(AuditSkillRun)
        .filter(
            AuditSkillRun.trigger.in_(("robot", "api")),
            AuditSkillRun.status == "running",
            AuditSkillRun.lease_until.isnot(None),
            AuditSkillRun.lease_until > now,
        )
        .limit(1)
        .first()
    )
    return row is not None


def _queued_age_sec(run: AuditSkillRun, now: datetime | None = None) -> float:
    created = _aware_utc(run.created_at)
    if created is None:
        return 0.0
    ref = now or _utc_now()
    return max(0.0, (ref - created).total_seconds())


async def _poll_run(run_id: str) -> AsyncIterator[tuple[str, dict | tuple[str, dict] | None]]:
    """轮询运行进度。产出 ("event_line", None)；终态时第二元为 (status, summary)；
    非终态结束时第二元为 {"reason": ...}（queued_stale / queued_busy / poll_timeout / poll_failures）。

    - 进度未变化不推（无空事件）；
    - 终态（succeeded/partial/failed/cancelled）推 channel_l_done 即停；
    - queued 超时且无人认领：推诚实文案后停（reason=queued_stale）；
    - queued 超时但有存活 worker：推排队文案，继续轮询至封顶（reason=queued_busy 仅当封顶时仍 queued）；
    - 10 分钟封顶：推「仍在执行」后停（reason=poll_timeout）；
    - 连续 3 次读失败推提示后停（reason=poll_failures）。
    """
    deadline = time.monotonic() + _POLL_MAX_SEC
    last_key = None
    last_progress: dict = {}
    failures = 0
    queued_stale_announced = False

    while time.monotonic() < deadline:
        await asyncio.sleep(_POLL_INTERVAL_SEC)
        run = None
        poll_db = None
        try:
            poll_db = SessionLocal()
            run = await rt.get_run(poll_db, run_id)
            if run is not None and run.status == "queued":
                now = _utc_now()
                age = _queued_age_sec(run, now)
                if age >= _QUEUED_STALE_SEC:
                    alive = _has_alive_ondemand_worker(poll_db, now)
                    if not alive:
                        if not queued_stale_announced:
                            queued_stale_announced = True
                            yield _sse("channel_l_progress", {
                                "run_id": run_id,
                                "done": 0,
                                "total": 0,
                                "message": _MSG_QUEUED_STALE,
                            }), None
                            await asyncio.sleep(_POLL_INTERVAL_SEC)
                        yield _sse("channel_l_progress", {
                            "run_id": run_id,
                            "done": 0,
                            "total": 0,
                            "message": _MSG_QUEUED_STALE,
                        }), {"reason": "queued_stale"}
                        return
                    busy_key = (0, 0, _MSG_QUEUED_BUSY)
                    if busy_key != last_key:
                        last_key = busy_key
                        last_progress = {"done": 0, "total": 0, "message": _MSG_QUEUED_BUSY}
                        yield _sse("channel_l_progress", {
                            "run_id": run_id,
                            "done": 0,
                            "total": 0,
                            "message": _MSG_QUEUED_BUSY,
                        }), None
                    continue
        except Exception:
            logger.warning("[ChannelL] 进度轮询读取失败 run_id=%s", run_id, exc_info=True)
        finally:
            if poll_db is not None:
                poll_db.close()

        if run is None:
            failures += 1
            if failures >= _MAX_CONSECUTIVE_POLL_FAILURES:
                yield _sse("channel_l_progress", {
                    "run_id": run_id,
                    "done": last_progress.get("done", 0),
                    "total": last_progress.get("total", 0),
                    "message": _MSG_POLL_FAILURES,
                }), {"reason": "poll_failures"}
                return
            continue
        failures = 0

        status = run.status
        progress = dict(run.progress or {})
        summary = dict(run.result_summary or {})
        if status in _TERMINAL_STATUSES:
            yield _sse("channel_l_done", {
                "run_id": run_id, "status": status, "result_summary": summary,
            }), (status, summary)
            return

        key = (progress.get("done"), progress.get("total"), progress.get("message"))
        if key != last_key and any([progress.get("done"), progress.get("total"), progress.get("message")]):
            last_key = key
            last_progress = progress
            yield _sse("channel_l_progress", {
                "run_id": run_id,
                "done": progress.get("done", 0),
                "total": progress.get("total", 0),
                "message": progress.get("message", ""),
            }), None

    # 封顶：区分仍在 queued（busy）与 running（timeout）
    poll_db = None
    end_reason = "poll_timeout"
    end_message = _MSG_POLL_TIMEOUT
    try:
        poll_db = SessionLocal()
        run = await rt.get_run(poll_db, run_id)
        if run is not None and run.status == "queued":
            now = _utc_now()
            if _queued_age_sec(run, now) >= _QUEUED_STALE_SEC and _has_alive_ondemand_worker(poll_db, now):
                end_reason = "queued_busy"
                end_message = _MSG_QUEUED_BUSY
    except Exception:
        logger.warning("[ChannelL] 封顶状态读取失败 run_id=%s", run_id, exc_info=True)
    finally:
        if poll_db is not None:
            poll_db.close()

    yield _sse("channel_l_progress", {
        "run_id": run_id,
        "done": last_progress.get("done", 0),
        "total": last_progress.get("total", 0),
        "message": end_message,
    }), {"reason": end_reason}


# ---------------------------------------------------------------------------
# 各意图流程（子生成器：产出 SSE 行，chunk 文本并入 reply_parts）
# ---------------------------------------------------------------------------


async def _flow_explain(reply_parts: list[str]) -> AsyncIterator[str]:
    reply_parts.append(_EXPLAIN_REPLY)
    yield _sse("chunk", {"content": _EXPLAIN_REPLY})


async def _flow_list(msg_db, text: str, user, reply_parts: list[str]) -> AsyncIterator[str]:
    # 与 start 工具同一口径：auditor（rank ≥ 1）及以上才允许枚举技能
    if _level(user) < ROLE_HIERARCHY["auditor"]:
        reply = "查看通道 L 技能列表需要审核员（auditor）及以上权限。"
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return
    yield _sse("thinking", {"step": 2, "label": "查询技能列表", "content": "正在查询已发布的通道 L 技能..."})
    mode = None
    if any(k in text for k in ("发现", "挖掘")):
        mode = "discover"
    elif any(k in text for k in ("复核", "复审", "过滤")):
        mode = "filter"
    skills = skills_svc.list_skills(msg_db, status=None, include_all=False)
    if mode is not None:
        skills = [s for s in skills if s.mode == mode]
    yield _sse("tool_call", {
        "tool": "list_audit_skills",
        "arguments": {"mode": mode},
        "tool_call_id": str(uuid_mod.uuid4()),
    })
    if not skills:
        reply = "当前没有已发布的通道 L 技能" + (f"（{_MODE_LABELS.get(mode, mode)}）。" if mode else "。")
    else:
        lines = [f"当前已发布的通道 L 技能（{len(skills)} 个）："]
        for s in skills:
            lines.append(
                f"- **{s.name}**（{s.slug}，{_MODE_LABELS.get(s.mode, s.mode)}）：{s.description or '无描述'}"
            )
        lines.append("\n绑定报告后告诉我用哪个技能复核即可。")
        reply = "\n".join(lines)
    reply_parts.append(reply)
    yield _sse("chunk", {"content": reply})


async def _flow_get(msg_db, session_id: str, message: str, report_id: str | None, user, reply_parts: list[str]) -> AsyncIterator[str]:
    run = _resolve_run(msg_db, message, report_id, getattr(user, "id", None))
    if run is None:
        reply = "未找到相关的通道 L 运行。可以先让我「用通道 L 复核这份报告」启动一次运行。"
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return
    if not _can_manage_run(run, user):
        reply = "仅运行触发者或 rule_admin 及以上可查看该运行。"
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return
    yield _sse("tool_call", {
        "tool": "get_channel_l_run",
        "arguments": {"run_id": str(run.id)},
        "tool_call_id": str(uuid_mod.uuid4()),
    })
    progress = dict(run.progress or {})
    label = _STATUS_LABELS.get(run.status, run.status)
    reply = f"运行 {run.id} 当前状态：**{label}**（{progress.get('done', 0)}/{progress.get('total', 0)}）。"
    if run.status in _TERMINAL_STATUSES:
        skill = msg_db.get(AuditSkill, run.skill_id)
        reply += "\n" + _summarize_terminal(
            str(run.id), run.status, dict(run.result_summary or {}),
            skill.mode if skill is not None else "filter",
        ).split("\n", 1)[1]
        _TERMINAL_RUN[session_id] = str(run.id)  # 落库时挂运行标记，支持「否决的是哪条」追问
    reply_parts.append(reply)
    yield _sse("chunk", {"content": reply})


def _detail_wanted_verdicts(text: str) -> list[str]:
    """按追问措辞选定结论桶；无结论词时给全量（否决→未复核→确认→异常）。"""
    if "否决" in text or "误报" in text:
        return ["rejected"]
    if "未复核" in text:
        return ["unreviewed"]
    if "确认" in text:
        return ["confirmed"]
    return ["rejected", "unreviewed", "confirmed", "error"]


def _render_detail_items(items: list[dict], verdicts: list[str]) -> str:
    lines: list[str] = []
    for v in verdicts:
        group = [it for it in items if it.get("verdict") == v]
        if not group:
            continue
        lines.append(f"**{_VERDICT_LABELS[v]} {len(group)} 条：**")
        for i, it in enumerate(group, 1):
            line = f"{i}. {it.get('title') or it.get('issue_id')}"
            reason = (it.get("reason") or "").strip()
            if reason:
                line += f"\n   理由：{reason}"
            lines.append(line)
    return "\n".join(lines)


async def _flow_detail(msg_db, session_id: str, message: str, report_id: str | None, user, reply_parts: list[str]) -> AsyncIterator[str]:
    """复核明细追问：从 result_summary["items"] 确定性渲染（不经 LLM，数字不漂移）。

    运行解析优先级：消息显式 run_id → 会话活动运行标记 → 本人最新运行。
    旧运行无 items 时回退按问题单 [通道L·疑似误报] 标注列举（明说语义差异）。
    """
    user_id = getattr(user, "id", None)
    run = None
    if _RUN_ID_RE.search(message or ""):
        run = _resolve_run(msg_db, message, report_id, user_id)
    if run is None:
        active_run_id = get_active_channel_l_run(
            session_id, str(user_id) if user_id is not None else None, db=msg_db
        )
        if active_run_id:
            try:
                run = msg_db.get(AuditSkillRun, uuid_mod.UUID(active_run_id))
            except ValueError:
                run = None
    if run is None:
        run = _resolve_run(msg_db, message, report_id, user_id)
    if run is None:
        reply = "未找到相关的通道 L 运行。可以先让我「用通道 L 复核这份报告」启动一次运行。"
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return
    if not _can_manage_run(run, user):
        reply = "仅运行触发者或 rule_admin 及以上可查看该运行。"
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return
    if run.status not in _TERMINAL_STATUSES:
        label = _STATUS_LABELS.get(run.status, run.status)
        reply = f"运行 {run.id} 尚未结束（当前：{label}），结束后再问我明细。"
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return

    yield _sse("tool_call", {
        "tool": "get_channel_l_run_detail",
        "arguments": {"run_id": str(run.id)},
        "tool_call_id": str(uuid_mod.uuid4()),
    })
    verdicts = _detail_wanted_verdicts(_normalize(message))
    summary = dict(run.result_summary or {})
    items = summary.get("items") or []
    if items:
        body = _render_detail_items(items, verdicts)
        if body:
            header = f"运行 {run.id} 复核明细"
            if summary.get("items_truncated"):
                header += f"（条目较多，仅记录前 {rt._MAX_SUMMARY_ITEMS} 条）"
            reply = f"{header}：\n{body}"
        else:
            labels = "、".join(_VERDICT_LABELS[v] for v in verdicts)
            reply = f"运行 {run.id} 没有「{labels}」的条目。"
    else:
        # 旧运行（无逐条明细）回退：按问题单上的通道 L 否决标注列举
        rejected = (
            msg_db.query(AuditIssue)
            .filter(AuditIssue.report_id == run.report_id)
            .filter(AuditIssue.ai_suggestion.like(f"{rt._AI_SUGGESTION_REJECTED_PREFIX}%"))
            .order_by(AuditIssue.created_at)
            .all()
        )
        if rejected and verdicts == ["rejected"]:
            lines = [
                "该运行未记录逐条明细（旧版本运行）。按问题单上的通道 L 标注，"
                "被否决（疑似误报）的问题如下（可能混合历次运行的标注）："
            ]
            for i, iss in enumerate(rejected[:20], 1):
                lines.append(f"{i}. {iss.title}")
            if len(rejected) > 20:
                lines.append(f"（共 {len(rejected)} 条，仅列前 20 条）")
            reply = "\n".join(lines)
        elif rejected:
            reply = (
                "该运行未记录逐条明细（旧版本运行），只能按问题单标注列出被否决项；"
                "请改用「否决的是哪条」追问。"
            )
        else:
            reply = "该运行未记录逐条明细（旧版本运行），问题单上也没有通道 L 标注可查。"
    reply_parts.append(reply)
    yield _sse("chunk", {"content": reply})
    _TERMINAL_RUN[session_id] = str(run.id)  # 追问链延续：本轮回复同样挂运行标记


async def _flow_cancel(msg_db, message: str, report_id: str | None, user, reply_parts: list[str]) -> AsyncIterator[str]:
    run = _resolve_run(msg_db, message, report_id, getattr(user, "id", None))
    if run is None:
        reply = "未找到可取消的通道 L 运行。"
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return
    if not _can_manage_run(run, user):
        reply = "仅运行触发者或 rule_admin 及以上可取消该运行。"
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return
    yield _sse("tool_call", {
        "tool": "cancel_channel_l_run",
        "arguments": {"run_id": str(run.id)},
        "tool_call_id": str(uuid_mod.uuid4()),
    })
    try:
        run = await rt.cancel_run(msg_db, str(run.id), str(getattr(user, "id", "")))
        reply = f"已取消运行 {run.id}。"
    except ValueError:
        # 已结束（终态竞态）：幂等告知当前状态
        run = await rt.get_run(msg_db, str(run.id))
        label = _STATUS_LABELS.get(run.status, run.status) if run is not None else "未知"
        reply = f"运行 {run.id if run else ''} 已结束（{label}），无需取消。"
    except Exception:
        # 瞬态故障（DB 抖动等）：错误落 chunk、流正常收尾，绝不让 SSE 生成器中途崩溃
        logger.exception("[ChannelL] 取消运行异常 run_id=%s", run.id)
        reply = "取消通道 L 运行时出现异常，请稍后重试。"
    reply_parts.append(reply)
    yield _sse("chunk", {"content": reply})


async def _flow_propose(msg_db, session_id: str, report_id: str | None, user, text: str, reply_parts: list[str]) -> AsyncIterator[str]:
    """start 意图：永远先出确认预览（discover 及任何高成本运行均不直接启动）。"""
    if _level(user) < ROLE_HIERARCHY["auditor"]:
        reply = "启动通道 L 运行需要审核员（auditor）及以上权限。"
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return
    if not report_id:
        reply = (
            "请先在「审核工作台」打开一份报告，再让我执行通道 L 任务"
            "（复核/发现都需要绑定报告上下文）。"
        )
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return
    try:
        require_report_access(msg_db, user, report_id)
    except HTTPException:
        reply = "你无权访问当前绑定的报告，无法启动通道 L 运行。"
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return

    yield _sse("thinking", {"step": 2, "label": "正在选择技能", "content": "正在匹配已发布的通道 L 技能..."})
    skill, skills = _resolve_skill(msg_db, text)
    if skill is None:
        if not skills:
            reply = "当前没有已发布的通道 L 技能，请联系规则管理员发布后再试。"
        else:
            lines = ["你想用哪个技能？当前已发布："]
            for s in skills:
                lines.append(f"- **{s.name}**（{s.slug}，{_MODE_LABELS.get(s.mode, s.mode)}）")
            lines.append("请指明技能名称后我再启动。")
            reply = "\n".join(lines)
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return

    estimate = _estimate_scope(msg_db, skill, report_id)
    label = _report_label(msg_db, report_id)
    _set_pending(_PendingProposal(
        session_id=session_id,
        user_id=str(getattr(user, "id", "") or "") or None,
        skill_id=str(skill.id),
        skill_slug=skill.slug,
        skill_name=skill.name,
        mode=skill.mode,
        report_id=str(report_id),
        ts=time.time(),
    ))
    reply = (
        f"我将对「{label}」启动通道 L **{_MODE_LABELS.get(skill.mode, skill.mode)}**，"
        f"技能：**{skill.name}**（{skill.slug}）。\n"
        f"预计处理：{estimate}。\n"
        "请回复「确认」开始执行，回复「取消」放弃。"
    )
    reply_parts.append(reply)
    yield _sse("chunk", {"content": reply})


async def _flow_start_confirmed(msg_db, session_id: str, proposal: _PendingProposal, user, reply_parts: list[str]) -> AsyncIterator[str]:
    """确认后的启动 + 轮询：tool_call → channel_l_started → progress → done → chunk 总结。"""
    # 启动前复读权限与报告访问（提案后状态可能已变化）
    if _level(user) < ROLE_HIERARCHY["auditor"]:
        reply = "启动通道 L 运行需要审核员（auditor）及以上权限。"
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return
    try:
        require_report_access(msg_db, user, proposal.report_id)
    except HTTPException:
        reply = "你无权访问该报告，无法启动通道 L 运行。"
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return

    yield _sse("thinking", {"step": 2, "label": "正在启动通道 L 运行", "content": f"技能：{proposal.skill_name}，正在写入运行台账..."})
    yield _sse("tool_call", {
        "tool": "start_channel_l_run",
        "arguments": {"skill_id": proposal.skill_id, "report_id": proposal.report_id},
        "tool_call_id": str(uuid_mod.uuid4()),
    })
    try:
        run = await rt.start_run(
            msg_db,
            rt.StartRunRequest(
                report_id=proposal.report_id,
                skill_id=proposal.skill_id,
                trigger="robot",
                session_id=session_id,
                created_by=str(getattr(user, "id", "") or "") or None,
            ),
        )
    except rt.ChannelLConflict as e:
        reply = (
            f"该报告已有进行中的通道 L 运行（{e.active_run_id}）。"
            "可以对我说「复核跑得怎么样了」查询进度，或「取消通道 L 运行」后再启动。"
        )
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return
    except rt.ChannelLOndemandDisabled as e:
        reply = str(e)
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return
    except ValueError as e:
        reply = f"无法启动通道 L 运行：{e}"
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return
    except Exception:
        # 瞬态故障（DB 抖动等）：错误落 chunk、流正常收尾，绝不让 SSE 生成器中途崩溃
        logger.exception("[ChannelL] 启动运行异常 session_id=%s", session_id)
        reply = "启动通道 L 运行时出现异常，请稍后重试。"
        reply_parts.append(reply)
        yield _sse("chunk", {"content": reply})
        return

    run_id = str(run.id)
    yield _sse("channel_l_started", {
        "run_id": run_id,
        "skill_id": str(run.skill_id),
        "skill_version_id": str(run.skill_version_id),
        "mode": proposal.mode,
        "report_id": str(run.report_id),
    })

    terminal: tuple[str, dict] | None = None
    poll_end: dict | None = None
    async for line, result in _poll_run(run_id):
        yield line
        if result is None:
            continue
        if isinstance(result, dict):
            poll_end = result
            break
        terminal = result

    if terminal is not None:
        reply = _summarize_terminal(run_id, terminal[0], terminal[1], proposal.mode)
        _TERMINAL_RUN[session_id] = run_id  # 落库时挂运行标记，支持「否决的是哪条」追问
    elif poll_end and poll_end.get("reason") == "queued_stale":
        reply = (
            f"通道 L 运行（ID：{run_id}）{_MSG_QUEUED_STALE}。"
            "也可在能力中心确认「按需 L」已开启。"
        )
    elif poll_end and poll_end.get("reason") == "queued_busy":
        reply = (
            f"通道 L 运行（ID：{run_id}）正在排队等待。"
            f"{_MSG_QUEUED_BUSY}。"
            "稍后可以对我说「复核跑得怎么样了」查询进度。"
        )
    elif poll_end and poll_end.get("reason") in ("poll_timeout", "poll_failures"):
        reply = (
            f"通道 L 运行已启动（ID：{run_id}），目前仍在执行中。"
            "稍后可以对我说「复核跑得怎么样了」查询进度，或前往通道 L 运行列表查看。"
        )
    else:
        reply = (
            f"通道 L 运行已启动（ID：{run_id}），目前仍在执行中。"
            "稍后可以对我说「复核跑得怎么样了」查询进度，或前往通道 L 运行列表查看。"
        )
    reply_parts.append(reply)
    yield _sse("chunk", {"content": reply})


# ---------------------------------------------------------------------------
# 入口（robot.py 在 session 事件后委托）
# ---------------------------------------------------------------------------


async def handle_channel_l_chat(
    *,
    session_id: str,
    message: str,
    report_id: str | None,
    user,
) -> AsyncIterator[str]:
    """通道 L 对话编排：产出完整 SSE 行序列（含结尾 done 事件）。

    消息持久化使用本函数自持会话（与 robot.py stream_db 同一模式）；
    进度轮询每次使用短生命周期会话，绝不长期占用连接。
    """
    user_id = getattr(user, "id", None)
    reply_parts: list[str] = []
    msg_db = SessionLocal()
    try:
        _save_message(msg_db, session_id, "user", message, user_id)
        yield _sse("thinking", {"step": 1, "label": "识别为通道 L 请求", "content": "正在判断通道 L 意图（解释/列表/启动/查询/明细/取消）..."})

        text = _normalize(message)
        pending = _get_pending(session_id, str(user_id) if user_id is not None else None, db=msg_db)
        if pending is not None:
            if _is_affirmative(message):
                _clear_pending(session_id)
                async for line in _flow_start_confirmed(msg_db, session_id, pending, user, reply_parts):
                    yield line
            elif _is_denial(message) or any(k in text for k in ("取消", "算了", "不用")):
                _clear_pending(session_id)
                reply = "已取消本次启动，未创建任何运行。需要时随时再告诉我。"
                reply_parts.append(reply)
                yield _sse("chunk", {"content": reply})
            else:
                # 新话题的通道 L 消息：旧提案作废（绝不启动），按新意图处理
                _clear_pending(session_id)
                pending = None
        if pending is None and not reply_parts:
            intent = _classify(text)
            if intent == "list":
                async for line in _flow_list(msg_db, text, user, reply_parts):
                    yield line
            elif intent == "get":
                async for line in _flow_get(msg_db, session_id, message, report_id, user, reply_parts):
                    yield line
            elif intent == "detail":
                async for line in _flow_detail(msg_db, session_id, message, report_id, user, reply_parts):
                    yield line
            elif intent == "cancel":
                async for line in _flow_cancel(msg_db, message, report_id, user, reply_parts):
                    yield line
            elif intent == "start":
                async for line in _flow_propose(msg_db, session_id, report_id, user, text, reply_parts):
                    yield line
            else:
                async for line in _flow_explain(reply_parts):
                    yield line

        if reply_parts:
            content = "".join(reply_parts)
            # 提案仍挂起（刚由 _flow_propose 创建）→ 落库内容尾部追加提案标记，
            # 使其他 worker 进程能从聊天记录派生同一提案。标记不进 SSE chunk 流。
            proposal = _PENDING.get(session_id)
            if proposal is not None:
                content += _encode_proposal_marker(proposal)
            # 终态总结/明细回复 → 追加运行标记，供「否决的是哪条」类追问派生活动运行
            terminal_run = _TERMINAL_RUN.pop(session_id, None)
            if terminal_run is not None:
                content += _encode_run_marker(terminal_run)
            _save_message(msg_db, session_id, "assistant", content, user_id)
    finally:
        msg_db.close()
    yield _sse("done", {"session_id": session_id})


# ---------------------------------------------------------------------------
# 问题排查诊断编排（spec §3）：issue_id 直进 / 活动标记追问 / 点名解析
# ---------------------------------------------------------------------------


def _parse_selection_index(message: str) -> int | None:
    text = _normalize(message)
    return int(text) - 1 if text.isdigit() else None


def _load_issue_for_triage(db, issue_id, user) -> tuple[AuditIssue | None, str | None]:
    try:
        issue = db.query(AuditIssue).filter(AuditIssue.id == issue_id).first()
    except Exception:
        issue = None
    if issue is None:
        return None, "问题不存在或已被删除，无法排查。请刷新问题中心后重试。"
    try:
        require_report_access(db, user, issue.report_id)
    except HTTPException:
        return None, "问题不存在或无权查看。"
    return issue, None


def _load_triage_history(db, session_id: str, user_id, limit: int = 10) -> list[dict]:
    q = db.query(RobotChatMessage).filter(RobotChatMessage.session_id == session_id)
    if user_id is not None:
        q = q.filter(RobotChatMessage.user_id == user_id)
    # 先取 limit+1 条，再剔除最后一条（刚落库的本轮 user 消息），保证历史窗口仍为 limit 条。
    rows = q.order_by(RobotChatMessage.created_at.desc()).limit(limit + 1).all()
    return [
        {"role": r.role, "content": strip_internal_markers(r.content)}
        for r in reversed(rows)
    ][:-1]  # 排除刚落库的本轮 user 消息


async def handle_issue_triage_chat(
    *,
    session_id: str,
    message: str,
    issue_id: str | None,
    report_id: str | None,
    user,
) -> AsyncIterator[str]:
    """问题排查对话编排：产出完整 SSE 行序列（含结尾 done 事件）。"""
    user_id = getattr(user, "id", None)
    reply_parts: list[str] = []
    marker: str | None = None
    msg_db = SessionLocal()
    try:
        _save_message(msg_db, session_id, "user", message, user_id)
        yield _sse("thinking", {"step": 1, "label": "识别为问题排查请求", "content": "正在定位目标问题并装配证据包..."})

        issue = None
        recon_pack = None
        followup = False
        done_early = False
        active = get_active_triage(session_id, str(user_id) if user_id is not None else None, db=msg_db)

        # 0. 待选择候选的数字回复
        if issue_id is None and active and active.get("kind") == "triage-select":
            idx = _parse_selection_index(message)
            ids = active.get("issue_ids") or []
            if idx is not None and 0 <= idx < len(ids):
                issue_id = ids[idx]
            else:
                reply = "请回复候选编号选择要排查的问题（换个话题则选择自动作废）。"
                reply_parts.append(reply)
                yield _sse("chunk", {"content": reply})
                marker = encode_triage_selection_marker(ids, active.get("report_id"), user_id)
                done_early = True

        # 1. 解析目标问题
        if not done_early:
            if issue_id:
                issue, error = _load_issue_for_triage(msg_db, issue_id, user)
            elif active and active.get("kind") == "triage":
                followup = True
                issue, error = _load_issue_for_triage(msg_db, active["issue_id"], user)
            else:
                if not report_id:
                    issue, error = None, "请先在问题中心点击「问机器人」，或绑定报告后告诉我要排查的问题。"
                else:
                    issue, candidates = issue_triage_service.resolve_issue_by_title(
                        msg_db, report_id, message
                    )
                    if issue is None and candidates:
                        lines = ["命中多个候选问题，请回复编号选择："]
                        for i, c in enumerate(candidates, 1):
                            lines.append(f"{i}. {c.title}")
                        reply = "\n".join(lines)
                        reply_parts.append(reply)
                        yield _sse("chunk", {"content": reply})
                        marker = encode_triage_selection_marker(
                            [str(c.id) for c in candidates], report_id, user_id
                        )
                        done_early = True
                        error = None
                    elif issue is None:
                        # P3-T2.3：点名 rule_code、无 audit_issue → 尝试基于勾稽结果的临时证据包
                        named_codes = issue_triage_service.extract_rule_codes(message)
                        if named_codes:
                            try:
                                require_report_access(msg_db, user, report_id)
                            except HTTPException:
                                error = "问题不存在或无权查看。"
                            else:
                                recon_pack = issue_triage_service.assemble_recon_only_pack(
                                    msg_db, report_id, named_codes
                                )
                                if recon_pack is None:
                                    error = "没有命中要排查的问题。请前往问题中心点击「问机器人」，或换个说法。"
                                else:
                                    error = None
                        else:
                            error = "没有命中要排查的问题。请前往问题中心点击「问机器人」，或换个说法。"
                    else:
                        error = None
            if not done_early and error:
                reply_parts.append(error)
                yield _sse("chunk", {"content": error})
                done_early = True  # 无标记：诊断上下文不建立

        # 2. 类型校验
        if not done_early and issue is not None and not issue_triage_service.is_triage_supported(issue):
            src = issue.issue_source or ""
            if src == "ai_audit":
                reply = "暂不支持该类排查（文本通道 C 产出）。"
            elif src == "channel_l":
                reply = "暂不支持该类排查（通道 L 产出）。"
            elif src == "manual":
                reply = "暂不支持该类排查（人工录入）。"
            else:
                reply = "首期仅支持数值勾稽类问题（规则/数据校验来源）的排查，该问题暂不支持。"
            reply_parts.append(reply)
            yield _sse("chunk", {"content": reply})
            done_early = True

        # 3. 装配证据包 + LLM 诊断
        if not done_early and (issue is not None or recon_pack is not None):
            if recon_pack is not None:
                pack = recon_pack
                history: list[dict] = []
                followup_message = None
            else:
                pack = issue_triage_service.assemble_evidence_pack(msg_db, issue)
                history = _load_triage_history(msg_db, session_id, user_id) if followup else []
                followup_message = message if followup else None
            messages = issue_triage_service.render_diagnosis_messages(
                pack, history=history, followup_message=followup_message
            )
            yield _sse("thinking", {"step": 2, "label": "调用大模型排查", "content": "证据包已装配，正在分析根因（公式错误/提取异常/真实差异）..."})
            if recon_pack is not None:
                # P3-T2.3：无问题单可绑定——明说来源，不回写、不建立诊断标记
                notice = "以下结论基于勾稽结果（未绑定问题单，不回写问题单）。\n"
                reply_parts.append(notice)
                yield _sse("chunk", {"content": notice})
            full = ""
            async for chunk_text in issue_triage_service.stream_issue_triage(messages):
                full += chunk_text
                reply_parts.append(chunk_text)
                yield _sse("chunk", {"content": chunk_text})
            # 首轮且 LLM 未失败 → 原子回写（spec §3.4）；recon-only 无行可写，跳过
            if issue is not None and not followup and not full.startswith("（LLM"):
                classification = issue_triage_service.parse_root_cause(full)
                issue_triage_service.append_triage_conclusion(msg_db, issue.id, classification, full)
            if issue is not None:
                marker = encode_triage_context_marker(str(issue.id), str(issue.report_id), user_id)

        if reply_parts:
            content = "".join(reply_parts)
            if marker is not None:
                content += marker
            _save_message(msg_db, session_id, "assistant", content, user_id)
    finally:
        msg_db.close()
    yield _sse("done", {"session_id": session_id})
