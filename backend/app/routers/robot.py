"""审文对话路由"""

import json
import uuid
from datetime import datetime, timedelta
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import func as sa_func
from sqlalchemy.orm import Session, joinedload
from starlette.responses import StreamingResponse

from ..core.config import settings
from ..core.data_access import require_report_access
from ..core.database import get_db, SessionLocal
from ..core.llm_client import get_chat_client, LLMClientError
from ..core.security import get_current_user
from ..models.models import RobotChatMessage, AuditSession, Report, AuditIssue, Fund, User
from ..services.robot_service import build_chat_context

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


class ChatRequest(BaseModel):
    session_id: str | None = None
    report_id: str | None = None
    message: str


@router.post("/robot/chat")
async def robot_chat(
    body: ChatRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """审文对话 — SSE 流式响应"""
    session_id = body.session_id or str(uuid.uuid4())
    user_id = current_user.id

    # 获取报告上下文（在 DI session 关闭前完成，结果传入闭包）
    report_context = ""
    if body.report_id:
        report = require_report_access(db, current_user, body.report_id)
        if report.parsed_structure:
            sections = report.parsed_structure.get("document_tree", [])
            section_titles = [s.get("title", "") for s in sections]
            report_context = f"报告类型: {report.report_type}\n报告期间: {report.period_end}\n章节: {', '.join(section_titles)}"

    # SSE 流式响应
    async def event_stream():
        # session event
        yield f"event: session\ndata: {json.dumps({'session_id': session_id})}\n\n"

        # thinking steps
        thinking_steps = [
            {"step": 1, "label": "检索相关规则", "content": "正在查找与您问题相关的审核规则..."},
            {"step": 2, "label": "检索报告上下文", "content": "正在加载报告相关数据..."},
        ]
        for step in thinking_steps:
            yield f"event: thinking\ndata: {json.dumps(step)}\n\n"

        # LLM 调用（如果任一模型 API Key 已配置）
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

            if settings.LLM_API_KEY or settings.LLM_CHAT_API_KEY:
                try:
                    full_reply = ""
                    async for chunk_text in _call_llm_stream(
                        body.message, body.report_id, stream_db, session_id, report_context, user_id,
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
                "content": m.content,
                "created_at": m.created_at.isoformat() if m.created_at else None,
            }
            for m in reversed(messages)
        ],
    }


async def _call_llm_stream(
    message: str,
    report_id: str | None,
    db: Session,
    session_id: str,
    report_context: str = "",
    user_id: str | None = None,
):
    """调用对话模型，异步生成器逐块返回（真流式）"""
    # 构建上下文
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

    messages = build_chat_context(
        session_id=session_id,
        user_message=message,
        report_context=report_context,
        history=[{"role": h.role, "content": h.content} for h in history],
    )

    # 真流式：逐块 yield，用户可即时看到每个 chunk
    try:
        client = get_chat_client()
        async for chunk_text in client.chat_stream(
            messages,
            temperature=0.6,
            max_tokens=1000,
            timeout=60.0,
        ):
            if chunk_text:
                yield chunk_text
    except LLMClientError as e:
        yield f"（LLM 调用失败：{str(e)}）"
    except Exception as e:
        yield f"（LLM 异常：{str(e)}）"
