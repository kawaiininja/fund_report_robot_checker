"""记忆模块路由：列表/详情/新建/编辑/确认/归档/删除 + 对话提炼

存储与规则见 services/memory_service.py（文件系统 Markdown）。
"""
import logging

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.llm_client import LLMClientError, assert_llm_mode_allowed
from ..core.security import get_current_user, require_role
from ..models.models import User
from ..services import memory_service
from ..services.audit_logger import log_action

router = APIRouter()
logger = logging.getLogger(__name__)

_READ_ROLES = ("admin", "rule_admin", "auditor", "reviewer")
_WRITE_ROLES = ("admin", "rule_admin")


class MemoryBody(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    tags: list[str] = []
    scopes: list[str] = []
    content: str = Field(min_length=1, max_length=4000)


class ProposeChatBody(BaseModel):
    session_id: str = Field(min_length=1, max_length=64)


@router.get("")
def list_memories(
    state: str = "pending",
    current_user: User = Depends(require_role(*_READ_ROLES)),
):
    if state not in memory_service.MEMORY_STATES:
        raise HTTPException(status_code=400, detail=f"非法的记忆状态: {state}")
    items = memory_service.list_memories(state)
    return {"items": items, "total": len(items)}


@router.post("/propose/chat")
async def propose_chat(
    body: ProposeChatBody,
    current_user: User = Depends(get_current_user),
):
    """手动触发对话提炼（同步）。任何登录用户可调用——仅写 pending，生效需确认。"""
    # 零 LLM 模式硬熔断：先于空会话早退，统一返回 503 ZERO_LLM_MODE_ENABLED
    assert_llm_mode_allowed()
    try:
        name = await memory_service.propose_from_chat(body.session_id)
    except memory_service.ProposeInFlight:
        raise HTTPException(status_code=409, detail="该会话正在提炼中，请稍候")
    except LLMClientError as e:
        raise HTTPException(status_code=502, detail=f"提炼失败（LLM）：{e}")
    return {"proposed": name is not None, "name": name}


@router.get("/{name}")
def get_memory(name: str, current_user: User = Depends(require_role(*_READ_ROLES))):
    return memory_service.read_memory(name)


@router.post("")
def create_memory(
    body: MemoryBody,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITE_ROLES)),
):
    name = memory_service.write_memory(
        "confirmed", title=body.title, tags=body.tags, scopes=body.scopes,
        content=body.content, source={"type": "manual", "ref": ""},
        confirmed_by=current_user.username,
    )
    memory_service.rebuild_index()
    memory_service.invalidate_memory_cache()
    log_action(db, user_id=current_user.id, action="create_memory", target_type="memory",
               target_id=name, new_value={"title": body.title, "tags": body.tags, "scopes": body.scopes})
    db.commit()
    return {"name": name}


@router.put("/{name}")
def update_memory(
    name: str,
    body: MemoryBody,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITE_ROLES)),
):
    old = memory_service.read_memory(name)
    memory_service.update_memory(name, title=body.title, tags=body.tags, scopes=body.scopes, content=body.content)
    memory_service.invalidate_memory_cache()
    log_action(db, user_id=current_user.id, action="update_memory", target_type="memory",
               target_id=name,
               old_value={"title": old["title"], "tags": old["tags"], "scopes": old["scopes"]},
               new_value={"title": body.title, "tags": body.tags, "scopes": body.scopes})
    db.commit()
    return {"name": name}


@router.post("/{name}/confirm")
def confirm_memory(
    name: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITE_ROLES)),
):
    memory_service.move_memory(name, "confirmed", confirmed_by=current_user.username)
    memory_service.invalidate_memory_cache()
    log_action(db, user_id=current_user.id, action="confirm_memory", target_type="memory", target_id=name)
    db.commit()
    return {"name": name}


@router.post("/{name}/archive")
def archive_memory(
    name: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITE_ROLES)),
):
    memory_service.move_memory(name, "archived")
    memory_service.invalidate_memory_cache()
    log_action(db, user_id=current_user.id, action="archive_memory", target_type="memory", target_id=name)
    db.commit()
    return {"name": name}


@router.delete("/{name}")
def delete_memory(
    name: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role(*_WRITE_ROLES)),
):
    memory_service.delete_memory(name)
    log_action(db, user_id=current_user.id, action="delete_memory", target_type="memory", target_id=name)
    db.commit()
    return {"name": name}
