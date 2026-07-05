"""规则引擎页面配置持久化 — 路由

API 端点：
- 模块注册管理（GET/POST/PUT/DELETE /api/page-config/modules）
- 视图状态读写（GET/PATCH/PUT/DELETE /api/page-config/state）
- 表单草稿读写（GET/PUT/DELETE /api/page-config/drafts）
"""

import logging

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import get_current_user, require_role
from ..models.models import User
from ..schemas.page_config import (
    ConflictDetail,
    DeleteResult,
    DraftOut,
    DraftUpsert,
    ModuleCreate,
    ModuleListOut,
    ModuleOut,
    ModuleUpdate,
    ReorderRequest,
    StateBatchOut,
    StateOut,
    StatePatch,
    StateUpsert,
)
from ..services import page_config_service as svc

router = APIRouter()
logger = logging.getLogger(__name__)


# ============================================================
# 模块注册接口（管理员）
# ============================================================


from ..services.page_config_cache import get_cached_modules, set_cached_modules

@router.get("/modules", response_model=ModuleListOut)
def list_modules(
    page_key: str = Query("rules_engine", description="页面标识"),
    include_inactive: bool = Query(False, description="是否包含已停用模块"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """获取页面所有模块（含层级树）"""
    cached = get_cached_modules(page_key, include_inactive)
    if cached:
        return cached

    modules = svc.list_modules(db, page_key, include_inactive=include_inactive)
    result = ModuleListOut(
        page_key=page_key,
        modules=[ModuleOut.model_validate(m) for m in modules],
    ).model_dump(mode="json")
    
    set_cached_modules(page_key, include_inactive, result)
    return result


@router.post("/modules", response_model=ModuleOut, status_code=status.HTTP_201_CREATED)
def create_module(
    payload: ModuleCreate,
    current_user: User = Depends(require_role("admin", "rule_admin")),
    db: Session = Depends(get_db),
):
    """新增模块（动态注册 Tab）"""
    module = svc.create_module(db, current_user, payload.model_dump())
    return ModuleOut.model_validate(module)


@router.put("/modules/reorder", response_model=ModuleListOut)
def reorder_modules(
    payload: ReorderRequest,
    current_user: User = Depends(require_role("admin", "rule_admin")),
    db: Session = Depends(get_db),
):
    """批量调整模块排序（必须在 /modules/{module_id} 之前注册，避免 "reorder" 被捕获为 module_id）"""
    modules = svc.reorder_modules(
        db, current_user, payload.page_key,
        [item.model_dump() for item in payload.items],
    )
    return ModuleListOut(
        page_key=payload.page_key,
        modules=[ModuleOut.model_validate(m) for m in modules],
    )


@router.put("/modules/{module_id}", response_model=ModuleOut)
def update_module(
    module_id: str,
    payload: ModuleUpdate,
    current_user: User = Depends(require_role("admin", "rule_admin")),
    db: Session = Depends(get_db),
):
    """更新模块（乐观锁）"""
    module = svc.update_module(db, current_user, module_id, payload.model_dump())
    return ModuleOut.model_validate(module)


@router.delete("/modules/{module_id}", response_model=DeleteResult)
def delete_module(
    module_id: str,
    current_user: User = Depends(require_role("admin")),
    db: Session = Depends(get_db),
):
    """删除模块（级联清理状态与草稿，仅 admin）"""
    svc.delete_module(db, current_user, module_id)
    return DeleteResult(success=True)


# ============================================================
# 视图状态接口（普通用户）
# ============================================================


from ..services.page_config_cache import get_cached_states, set_cached_states

@router.get("/state", response_model=StateBatchOut)
def list_states(
    page_key: str = Query("rules_engine"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """批量获取当前用户在该页面所有模块的状态"""
    cached = get_cached_states(page_key, str(current_user.id))
    if cached:
        return cached

    states = svc.list_states(db, current_user, page_key)
    result = StateBatchOut(
        page_key=page_key,
        states=[StateOut.model_validate(s) for s in states],
    ).model_dump(mode="json")
    
    set_cached_states(page_key, str(current_user.id), result)
    return result


@router.get("/state/{module_key}", response_model=StateOut)
def get_state(
    module_key: str,
    page_key: str = Query("rules_engine"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """获取单模块状态"""
    state = svc.get_state(db, current_user, page_key, module_key)
    if state is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="状态不存在")
    return StateOut.model_validate(state)


@router.put("/state/{module_key}", response_model=StateOut)
def put_state(
    module_key: str,
    payload: StateUpsert,
    page_key: str = Query("rules_engine"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """视图状态整文档覆盖（PUT）"""
    state = svc.upsert_state(
        db, current_user, page_key, module_key,
        payload.state_data, payload.version, payload.change_type,
    )
    return StateOut.model_validate(state)


@router.patch("/state/{module_key}", response_model=StateOut)
def patch_state(
    module_key: str,
    payload: StatePatch,
    page_key: str = Query("rules_engine"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """视图状态部分更新（PATCH, merge patch）

    客户端只发送变更字段，服务端合并。各字段独立 last-write-wins。
    """
    state = svc.patch_state(
        db, current_user, page_key, module_key,
        payload.state_data, payload.version, payload.change_type,
    )
    return StateOut.model_validate(state)


@router.delete("/state/{module_key}", response_model=DeleteResult)
def delete_state(
    module_key: str,
    page_key: str = Query("rules_engine"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """清除单模块状态（重置）"""
    svc.delete_state(db, current_user, page_key, module_key)
    return DeleteResult(success=True)


# ============================================================
# 表单草稿接口
# ============================================================


@router.get("/drafts/{module_key}", response_model=DraftOut)
def get_draft(
    module_key: str,
    page_key: str = Query("rules_engine"),
    draft_type: str = Query(..., description="new_rule/edit_rule/import_config 等"),
    target_id: str | None = Query(None, description="编辑场景的目标对象 ID"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """获取草稿（含惰性校验：target_id 对象不存在时自动清理）"""
    draft = svc.get_draft(db, current_user, page_key, module_key, draft_type, target_id)
    if draft is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="草稿不存在")
    return DraftOut.model_validate(draft)


@router.put("/drafts/{module_key}", response_model=DraftOut)
def upsert_draft(
    module_key: str,
    payload: DraftUpsert,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """保存/更新草稿（乐观锁）"""
    data = payload.model_dump()
    data["module_key"] = module_key
    draft = svc.upsert_draft(db, current_user, data)
    return DraftOut.model_validate(draft)


@router.delete("/drafts/{module_key}", response_model=DeleteResult)
def delete_draft(
    module_key: str,
    page_key: str = Query("rules_engine"),
    draft_type: str = Query(...),
    target_id: str | None = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """删除草稿"""
    svc.delete_draft(db, current_user, page_key, module_key, draft_type, target_id)
    return DeleteResult(success=True)
