"""审文对话路由"""

import json
import uuid
from datetime import datetime
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func as sa_func
from sqlalchemy.orm import Session, joinedload
from starlette.responses import StreamingResponse

from ..core.config import settings
from ..core.data_access import require_report_access
from ..core.database import get_db, SessionLocal
from ..core.llm_client import assert_llm_mode_allowed
from ..core.security import get_current_user
from ..models.models import RobotChatMessage, Report, AuditIssue, User
from ..services import kg_service
from ..services import robot_channel_l_tools
from ..services.audit_metrics import compute_recent_audit_quality
from ..services.robot_service import (
    OUT_OF_SCOPE_REPLY,
    format_report_issue_stats_reply,
    is_report_issue_question,
    normalize_issue_stats,
    stream_data_chat,
    stream_general_chat,
    stream_kg_chat,
    understand_query,
)

router = APIRouter()


@router.get("/robot/diary")
async def robot_diary(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """审文工作日记 — 聚合当日审核活动"""
    now = datetime.now()
    today_start = now.replace(hour=0, minute=0, second=0, microsecond=0)

    diary_entries = []

    # 1. 查询今日审核完成的报告（含基金名称和问题数）
    completed_reports = (
        db.query(Report)
        .options(joinedload(Report.fund))
        .filter(Report.status.in_(["审核完成", "审核中"]))
        .filter(Report.created_at >= today_start)
        .order_by(Report.created_at.desc())
        .limit(10)
        .all()
    )

    for report in completed_reports:
        fund_name = report.fund.name if report.fund else "未知基金"
        report_type = report.report_type or "报告"
        created_time = report.created_at.strftime("%H:%M") if report.created_at else now.strftime("%H:%M")

        # 统计该报告的问题数
        issue_counts = (
            db.query(AuditIssue.severity, sa_func.count().label("cnt"))
            .filter(AuditIssue.report_id == report.id)
            .group_by(AuditIssue.severity)
            .all()
        )
        severity_map = {row.severity: row.cnt for row in issue_counts}
        total_issues = sum(severity_map.values())
        danger_count = severity_map.get("danger", 0)

        if total_issues > 0:
            content = f'审核 **{fund_name}** {report_type}，发现 **{total_issues} 条问题**'
            if danger_count > 0:
                content += f'，其中 {danger_count} 条严重问题。'
            else:
                content += '。'
            # 构建 thinking 摘要
            severity_parts = []
            for sev, cnt in severity_map.items():
                label = {"danger": "严重", "warning": "警告", "info": "提示"}.get(sev, sev)
                severity_parts.append(f"{label} {cnt} 条")
            thinking = f"报告类型: {report_type}，问题分布: {'、'.join(severity_parts)}。"
        else:
            content = f'完成 **{fund_name}** {report_type}审核，自动通过。'
            thinking = f"报告类型: {report_type}，未发现异常问题，各项指标均在正常范围内。"

        diary_entries.append({
            "time": created_time,
            "content": content,
            "thinking": thinking,
        })

    # 2. 如果今日无审核记录，返回默认条目
    if not diary_entries:
        diary_entries.append({
            "time": now.strftime("%H:%M"),
            "content": "今日暂无审核任务，审文待命中。",
            "thinking": "系统就绪，等待新的报告文件到达。",
        })

    return {"entries": diary_entries}


class IssueStatsIn(BaseModel):
    danger: int = 0
    warning: int = 0
    info: int = 0
    skip: int = 0


class ChatRequest(BaseModel):
    session_id: str | None = None
    report_id: str | None = None
    message: str
    # 与审核工作台面板四维统计对齐（前端传入，优先使用）
    issue_stats: IssueStatsIn | None = None
    # 问题排查：问题中心「问机器人」注入（直进诊断，跳过意图分类）
    issue_id: str | None = None


def _report_label(db: Session, report_id: str) -> str:
    report = (
        db.query(Report)
        .options(joinedload(Report.fund))
        .filter(Report.id == report_id)
        .first()
    )
    if not report:
        return "当前报告"
    fund_name = report.fund.name if report.fund else "未知基金"
    return f"{fund_name} {report.report_type or '报告'}"


def _db_issue_stats(db: Session, report_id: str) -> dict[str, int]:
    """无前端面板统计时的降级：仅基于 audit_issue 表（不含面板合成的 UFA 失败项）。"""
    rows = (
        db.query(AuditIssue.severity, AuditIssue.status)
        .filter(AuditIssue.report_id == report_id)
        .all()
    )
    stats = {"danger": 0, "warning": 0, "info": 0, "skip": 0}
    for severity, status in rows:
        if severity == "danger":
            stats["danger"] += 1
        elif severity == "warning":
            stats["warning"] += 1
        elif severity == "info":
            stats["info"] += 1
        if status == "已忽略" or severity == "skip":
            stats["skip"] += 1
    return stats


def _resolve_report_issue_stats(body: ChatRequest, db: Session) -> tuple[dict[str, int], bool]:
    """返回 (四维统计, 是否来自审核面板 issue_stats)。"""
    from_panel = body.issue_stats is not None
    if from_panel:
        stats = normalize_issue_stats(body.issue_stats.model_dump())
    else:
        stats = _db_issue_stats(db, body.report_id)
    return stats, from_panel


def _report_issue_stats_source_note(from_panel: bool) -> str:
    if from_panel:
        return "审核面板实时统计"
    return "数据库 audit_issue 表（不含面板 UFA 合成项）"


@router.post("/robot/chat")
async def robot_chat(
    body: ChatRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """审文对话 — SSE 流式响应"""
    # 零 LLM 模式硬熔断：SSE 流启动后无法回退 HTTP 503，必须在创建生成器前熔断
    # （显式裁定：一并阻断确定性的「报告问题统计」子分支，符合规格 §3.1 契约）
    assert_llm_mode_allowed()
    session_id = body.session_id or str(uuid.uuid4())
    user_id = current_user.id

    # 指定报告时校验访问权限
    if body.report_id:
        require_report_access(db, current_user, body.report_id)

    # SSE 流式响应
    async def event_stream():
        # session event
        yield f"event: session\ndata: {json.dumps({'session_id': session_id})}\n\n"

        # 问题排查：显式 issue_id 直进诊断（spec §3.1-1，跳过意图分类）
        if body.issue_id:
            async for line in robot_channel_l_tools.handle_issue_triage_chat(
                session_id=session_id,
                message=body.message,
                issue_id=body.issue_id,
                report_id=body.report_id,
                user=current_user,
            ):
                yield line
            return

        # 通道 L 工具编排（spec §3.1-3：明确意图优先于诊断追问/点名）。
        # 明细追问（「否决的是哪条」）无通道 L 关键词，靠会话活动运行标记放行。
        if (
            robot_channel_l_tools.looks_like_channel_l_intent(body.message)
            or robot_channel_l_tools.is_confirmation_reply(session_id, body.message, user_id)
            or (
                robot_channel_l_tools.looks_like_run_detail_query(body.message)
                and robot_channel_l_tools.has_active_channel_l_run(session_id, user_id)
            )
        ):
            async for line in robot_channel_l_tools.handle_channel_l_chat(
                session_id=session_id,
                message=body.message,
                report_id=body.report_id,
                user=current_user,
            ):
                yield line
            return

        # 问题排查：候选选择回复 / 活动标记追问 / diagnose 意图点名（spec §3.1-2/4）。
        # 报告统计查询豁免：落入既有确定性统计流程，不进诊断。
        if not is_report_issue_question(body.message) and (
            robot_channel_l_tools.has_pending_triage_selection(session_id, user_id)
            or robot_channel_l_tools.has_active_triage(session_id, user_id)
            or robot_channel_l_tools.looks_like_triage_intent(body.message)
        ):
            async for line in robot_channel_l_tools.handle_issue_triage_chat(
                session_id=session_id,
                message=body.message,
                issue_id=None,
                report_id=body.report_id,
                user=current_user,
            ):
                yield line
            return

        # 第 1 步：语义理解
        yield f"event: thinking\ndata: {json.dumps({'step': 1, 'label': '语义理解', 'content': '正在理解您的问题意图，提取检索关键词...'})}\n\n"

        stream_db = SessionLocal()
        try:
            # 用户消息与助手消息统一使用 stream_db，避免会话不一致
            try:
                user_msg = RobotChatMessage(
                    session_id=session_id,
                    role="user",
                    content=body.message,
                    user_id=user_id,
                )
                stream_db.add(user_msg)
                stream_db.commit()
            except Exception:
                stream_db.rollback()
                import logging
                logging.getLogger(__name__).warning(
                    "保存用户消息失败 session_id=%s", session_id, exc_info=True,
                )

            # 「这份报告有什么问题」→ 绑定工作台当前报告 + 面板四维统计（确定性回复）
            wants_report_issues = is_report_issue_question(body.message)
            if wants_report_issues and not body.report_id:
                tip = (
                    "请先在「审核工作台」打开一份报告，再问「这份报告有什么问题」。"
                    "我会按审核面板上的严重 / 警告 / 提示 / 跳过四个维度回答。"
                )
                yield f"event: thinking\ndata: {json.dumps({'step': 2, 'label': '缺少报告上下文', 'content': '未绑定审核工作台当前报告。'})}\n\n"
                yield f"event: chunk\ndata: {json.dumps({'content': tip})}\n\n"
                try:
                    stream_db.add(RobotChatMessage(
                        session_id=session_id, role="assistant", content=tip, user_id=user_id,
                    ))
                    stream_db.commit()
                except Exception:
                    stream_db.rollback()
                yield f"event: done\ndata: {json.dumps({'session_id': session_id})}\n\n"
                return

            if wants_report_issues and body.report_id:
                label = _report_label(stream_db, body.report_id)
                stats, from_panel = _resolve_report_issue_stats(body, stream_db)
                source_note = _report_issue_stats_source_note(from_panel)
                reply = format_report_issue_stats_reply(label, stats, panel_aligned=from_panel)
                yield f"event: thinking\ndata: {json.dumps({'step': 2, 'label': '读取当前报告问题', 'content': f'已绑定「{label}」，统计来源：{source_note}。'})}\n\n"
                yield f"event: chunk\ndata: {json.dumps({'content': reply})}\n\n"
                try:
                    stream_db.add(RobotChatMessage(
                        session_id=session_id, role="assistant", content=reply, user_id=user_id,
                    ))
                    stream_db.commit()
                except Exception:
                    stream_db.rollback()
                yield f"event: done\ndata: {json.dumps({'session_id': session_id})}\n\n"
                return

            if settings.LLM_API_KEY or settings.LLM_CHAT_API_KEY:
                understanding = await understand_query(body.message)
                related = understanding.get("project_related")
                query_type = understanding.get("query_type")
                intent_hint = understanding.get("intent") or body.message
                data_report = None

                # LLM 也可能判为 report_issues：有 report_id 时走确定性统计
                if query_type == "report_issues" and body.report_id:
                    label = _report_label(stream_db, body.report_id)
                    stats, from_panel = _resolve_report_issue_stats(body, stream_db)
                    source_note = _report_issue_stats_source_note(from_panel)
                    reply = format_report_issue_stats_reply(label, stats, panel_aligned=from_panel)
                    yield f"event: thinking\ndata: {json.dumps({'step': 2, 'label': '识别为当前报告问题查询', 'content': f'已绑定「{label}」，统计来源：{source_note}。'})}\n\n"
                    yield f"event: chunk\ndata: {json.dumps({'content': reply})}\n\n"
                    try:
                        stream_db.add(RobotChatMessage(
                            session_id=session_id, role="assistant", content=reply, user_id=user_id,
                        ))
                        stream_db.commit()
                    except Exception:
                        stream_db.rollback()
                    yield f"event: done\ndata: {json.dumps({'session_id': session_id})}\n\n"
                    return

                if query_type == "data_query":
                    # 数据查询 → 确定性计算审核质量指标，LLM 仅组织语言
                    yield f"event: thinking\ndata: {json.dumps({'step': 2, 'label': '识别为数据查询', 'content': f'该问题需要查询实时审核数据（{intent_hint}），正在计算指标...'})}\n\n"
                    data_report = compute_recent_audit_quality(stream_db, workdays=3)
                    win = data_report["window"]
                    yield f"event: thinking\ndata: {json.dumps({'step': 3, 'label': '查询审核数据库', 'content': f'已统计 {win["start"]} 至 {win["end"]}（{len(win["workdays"])} 个工作日）的审核数据：完成审核 {data_report["reports_audited"]} 份，发现问题 {data_report["issues"]["total"]} 条，正在生成回答...'})}\n\n"
                    reply_kind = "data"
                    kg_chunks = None
                elif query_type == "general" or (query_type is None and related is False):
                    # 非项目问题 → 模型自身能力直接回答
                    yield f"event: thinking\ndata: {json.dumps({'step': 2, 'label': '问题路由', 'content': f'该问题与项目无关（{intent_hint}），将由模型自身知识回答。'})}\n\n"
                    reply_kind = "general"
                    kg_chunks = None
                else:
                    # 项目问题（或无法判定）→ 优先检索知识图谱
                    kw_hint = "、".join(understanding.get("keywords") or []) or body.message
                    yield f"event: thinking\ndata: {json.dumps({'step': 2, 'label': '检索知识图谱', 'content': f'该问题涉及项目本身，正在知识图谱中查找：{kw_hint}'})}\n\n"
                    kg_chunks = kg_service.retrieve(body.message, understanding.get("keywords"))

                    if kg_chunks:
                        sources = "、".join(sorted({c.source for c in kg_chunks}))
                        yield f"event: thinking\ndata: {json.dumps({'step': 3, 'label': '知识图谱增强', 'content': f'已检索到 {len(kg_chunks)} 段相关内容（来源：{sources}），正在结合知识图谱生成回答...'})}\n\n"
                        reply_kind = "kg"
                    elif related is True:
                        # 项目问题但知识图谱未命中 → 固定超纲回复（不调用 LLM）
                        yield f"event: thinking\ndata: {json.dumps({'step': 3, 'label': '未检索到相关内容', 'content': '知识图谱中没有与该问题相关的内容。'})}\n\n"
                        yield f"event: chunk\ndata: {json.dumps({'content': OUT_OF_SCOPE_REPLY})}\n\n"
                        try:
                            stream_db.add(RobotChatMessage(
                                session_id=session_id,
                                role="assistant",
                                content=OUT_OF_SCOPE_REPLY,
                                user_id=user_id,
                            ))
                            stream_db.commit()
                        except Exception:
                            stream_db.rollback()
                        yield f"event: done\ndata: {json.dumps({'session_id': session_id})}\n\n"
                        return
                    else:
                        # 语义理解失败的降级：KG 未命中 → 回退模型自身能力回答
                        yield f"event: thinking\ndata: {json.dumps({'step': 3, 'label': '回退通用回答', 'content': '知识图谱中未检索到相关内容，改用模型自身知识回答。'})}\n\n"
                        reply_kind = "general"
                        kg_chunks = None

                try:
                    full_reply = ""
                    async for chunk_text in _call_llm_stream(
                        body.message, reply_kind, kg_chunks, stream_db, session_id, user_id,
                        data_report=data_report,
                    ):
                        if chunk_text:
                            full_reply += chunk_text
                            yield f"event: chunk\ndata: {json.dumps({'content': chunk_text})}\n\n"

                    # 保存助手回复
                    assistant_msg = RobotChatMessage(
                        session_id=session_id,
                        role="assistant",
                        content=full_reply,
                        user_id=user_id,
                    )
                    stream_db.add(assistant_msg)
                    stream_db.commit()
                except Exception as e:
                    error_msg = f"LLM 调用失败：{str(e)}"
                    yield f"event: chunk\ndata: {json.dumps({'content': error_msg})}\n\n"
                    assistant_msg = RobotChatMessage(
                        session_id=session_id,
                        role="assistant",
                        content=error_msg,
                        user_id=user_id,
                    )
                    stream_db.add(assistant_msg)
                    stream_db.commit()
            else:
                # Mock 回复（无 LLM API Key 时）
                mock_reply = f"收到你的问题：「{body.message}」。我正在分析中，但当前未配置 LLM API Key，无法进行真实推理。请在环境变量中设置 LLM_API_KEY 以启用 AI 功能。"
                yield f"event: chunk\ndata: {json.dumps({'content': mock_reply})}\n\n"

                assistant_msg = RobotChatMessage(
                    session_id=session_id,
                    role="assistant",
                    content=mock_reply,
                    user_id=user_id,
                )
                stream_db.add(assistant_msg)
                stream_db.commit()

            yield f"event: done\ndata: {json.dumps({'session_id': session_id})}\n\n"
        finally:
            stream_db.close()

    return StreamingResponse(event_stream(), media_type="text/event-stream")


@router.get("/robot/history/{session_id}")
async def get_chat_history(
    session_id: str,
    limit: int = 20,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取对话历史"""
    messages = (
        db.query(RobotChatMessage)
        .filter(
            RobotChatMessage.session_id == session_id,
            RobotChatMessage.user_id == current_user.id,
        )
        .order_by(RobotChatMessage.created_at.desc())
        .limit(limit)
        .all()
    )
    return {
        "session_id": session_id,
        "messages": [
            {
                "id": str(m.id),
                "role": m.role,
                # 提案标记只是机器状态，绝不外泄给前端渲染/用户
                "content": robot_channel_l_tools.strip_internal_markers(m.content),
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in reversed(messages)
        ],
    }


@router.get("/robot/sessions")
async def list_chat_sessions(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """当前用户的对话会话列表（按最后活跃倒序，最多 20 个）"""
    rows = (
        db.query(
            RobotChatMessage.session_id,
            sa_func.count().label("cnt"),
            sa_func.max(RobotChatMessage.created_at).label("last_at"),
        )
        .filter(RobotChatMessage.user_id == current_user.id)
        .group_by(RobotChatMessage.session_id)
        .order_by(sa_func.max(RobotChatMessage.created_at).desc())
        .limit(20)
        .all()
    )

    sessions = []
    for r in rows:
        first_user_msg = (
            db.query(RobotChatMessage.content)
            .filter(
                RobotChatMessage.session_id == r.session_id,
                RobotChatMessage.user_id == current_user.id,
                RobotChatMessage.role == "user",
            )
            .order_by(RobotChatMessage.created_at.asc())
            .first()
        )
        title = first_user_msg[0][:40] if first_user_msg and first_user_msg[0] else "（空会话）"
        sessions.append({
            "session_id": str(r.session_id),
            "title": title,
            "last_active_at": r.last_at.isoformat() if r.last_at else None,
            "message_count": r.cnt,
        })
    return {"sessions": sessions}


@router.delete("/robot/sessions/{session_id}")
async def delete_chat_session(
    session_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """删除当前用户的指定会话（物理删除该 session 下全部消息）"""
    deleted = (
        db.query(RobotChatMessage)
        .filter(
            RobotChatMessage.session_id == session_id,
            RobotChatMessage.user_id == current_user.id,
        )
        .delete(synchronize_session=False)
    )
    if deleted == 0:
        raise HTTPException(status_code=404, detail="会话不存在或无权删除")
    db.commit()
    return {"session_id": session_id, "deleted": deleted}


async def _call_llm_stream(
    message: str,
    reply_kind: str,
    kg_chunks: list | None,
    db: Session,
    session_id: str,
    user_id: str | None = None,
    data_report: dict | None = None,
):
    """按路由结果调用对话模型（数据查询 / KG 增强 / 通用回答），异步生成器逐块返回"""
    history_query = db.query(RobotChatMessage).filter(
        RobotChatMessage.session_id == session_id,
    )
    if user_id is not None:
        history_query = history_query.filter(RobotChatMessage.user_id == user_id)
    history = (
        history_query
        .order_by(RobotChatMessage.created_at.desc())
        .limit(10)
        .all()
    )
    history = list(reversed(history))
    # 提案标记绝不进入 LLM 上下文（省 token，也避免模型复述伪造标记）
    history_dicts = [
        {"role": h.role, "content": robot_channel_l_tools.strip_internal_markers(h.content)}
        for h in history
    ]

    if reply_kind == "data":
        stream = stream_data_chat(message, data_report or {}, history=history_dicts)
    elif reply_kind == "kg":
        stream = stream_kg_chat(message, kg_chunks or [], history=history_dicts)
    else:
        stream = stream_general_chat(message, history=history_dicts)
    async for chunk_text in stream:
        yield chunk_text
