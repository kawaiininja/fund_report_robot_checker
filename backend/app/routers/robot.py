"""审文对话路由"""

import json
import uuid
from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy.orm import Session
from starlette.responses import StreamingResponse

from ..core.config import settings
from ..core.database import get_db
from ..core.security import get_current_user
from ..models.models import RobotChatMessage, AuditSession, Report, User
from ..services.robot_service import build_chat_context

router = APIRouter()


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

    # 保存用户消息
    user_msg = RobotChatMessage(
        session_id=session_id,
        role="user",
        content=body.message,
    )
    db.add(user_msg)
    db.commit()

    # 获取报告上下文
    report_context = ""
    if body.report_id:
        report = db.query(Report).filter(Report.id == body.report_id).first()
        if report and report.parsed_structure:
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

        # LLM 调用（如果 API Key 已配置）
        if settings.LLM_API_KEY:
            try:
                reply_chunks = await _call_llm(body.message, body.report_id, db, session_id, report_context)
                full_reply = ""
                for chunk in reply_chunks:
                    full_reply += chunk
                    yield f"event: chunk\ndata: {json.dumps({'content': chunk})}\n\n"

                # 保存助手回复
                assistant_msg = RobotChatMessage(
                    session_id=session_id,
                    role="assistant",
                    content=full_reply,
                )
                db.add(assistant_msg)
                db.commit()
            except Exception as e:
                error_msg = f"LLM 调用失败：{str(e)}"
                yield f"event: chunk\ndata: {json.dumps({'content': error_msg})}\n\n"
                assistant_msg = RobotChatMessage(
                    session_id=session_id,
                    role="assistant",
                    content=error_msg,
                )
                db.add(assistant_msg)
                db.commit()
        else:
            # Mock 回复（无 LLM API Key 时）
            mock_reply = f"收到你的问题：「{body.message}」。我正在分析中，但当前未配置 LLM API Key，无法进行真实推理。请在环境变量中设置 LLM_API_KEY 以启用 AI 功能。"
            yield f"event: chunk\ndata: {json.dumps({'content': mock_reply})}\n\n"

            assistant_msg = RobotChatMessage(
                session_id=session_id,
                role="assistant",
                content=mock_reply,
            )
            db.add(assistant_msg)
            db.commit()

        yield f"event: done\ndata: {json.dumps({'session_id': session_id})}\n\n"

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
        .filter(RobotChatMessage.session_id == session_id)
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


async def _call_llm(
    message: str,
    report_id: str | None,
    db: Session,
    session_id: str,
    report_context: str = "",
) -> list[str]:
    """调用 LLM API，返回分块回复"""
    import httpx

    # 构建上下文
    history = (
        db.query(RobotChatMessage)
        .filter(RobotChatMessage.session_id == session_id)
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

    # 调用 OpenAI 兼容 API
    chunks = []
    async with httpx.AsyncClient(timeout=60.0) as client:
        async with client.stream(
            "POST",
            f"{settings.LLM_API_BASE}/chat/completions",
            headers={"Authorization": f"Bearer {settings.LLM_API_KEY}"},
            json={
                "model": settings.LLM_MODEL,
                "messages": messages,
                "stream": True,
                "max_tokens": 1000,
            },
        ) as response:
            async for line in response.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data = line[6:]
                if data == "[DONE]":
                    break
                try:
                    chunk = json.loads(data)
                    delta = chunk.get("choices", [{}])[0].get("delta", {})
                    content = delta.get("content", "")
                    if content:
                        chunks.append(content)
                except json.JSONDecodeError:
                    continue

    return chunks if chunks else ["（LLM 未返回内容）"]
