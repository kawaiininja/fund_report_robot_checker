"""规则引擎页面配置持久化 — Service 层

实现方案 docs/规则引擎页面配置持久化方案.md 的全部业务逻辑：
- 模块注册 CRUD（乐观锁）
- 视图状态 CRUD（乐观锁 + merge patch）
- 表单草稿 CRUD（乐观锁 + 惰性校验 + 部分唯一索引）
- 变更审计日志
"""

import logging
import uuid
from datetime import datetime, timezone
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import and_, select
from sqlalchemy.orm import Session

from ..models.models import (
    ConfigChangeLog,
    ModuleFormDraft,
    ModuleViewState,
    PageModuleRegistry,
    User,
)
from .page_config_cache import invalidate_modules_cache, invalidate_states_cache
from .rule_version_service import _increment_ruleset_revision
from .worker_sync_service import broadcast_reload

logger = logging.getLogger(__name__)


class VersionConflictError(HTTPException):
    """乐观锁版本冲突异常"""

    def __init__(self, current_version: int, your_version: int):
        super().__init__(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "VERSION_CONFLICT",
                "message": "数据已被其他会话修改，请刷新后重试",
                "current_version": current_version,
                "your_version": your_version,
            },
        )


# ============================================================
# 模块注册
# ============================================================


def list_modules(db: Session, page_key: str, include_inactive: bool = False) -> list[PageModuleRegistry]:
    """获取页面所有模块（按 sort_order 排序）"""
    stmt = select(PageModuleRegistry).where(PageModuleRegistry.page_key == page_key)
    if not include_inactive:
        stmt = stmt.where(PageModuleRegistry.is_active == True)  # noqa: E712
    stmt = stmt.order_by(PageModuleRegistry.sort_order)
    return list(db.execute(stmt).scalars().all())


def get_module(db: Session, module_id: str) -> PageModuleRegistry | None:
    return db.get(PageModuleRegistry, uuid.UUID(module_id))


def get_module_by_key(db: Session, page_key: str, module_key: str) -> PageModuleRegistry | None:
    stmt = select(PageModuleRegistry).where(
        and_(
            PageModuleRegistry.page_key == page_key,
            PageModuleRegistry.module_key == module_key,
        )
    )
    return db.execute(stmt).scalar_one_or_none()


def create_module(db: Session, user: User, data: dict) -> PageModuleRegistry:
    """新增模块（动态注册 Tab）"""
    existing = get_module_by_key(db, data["page_key"], data["module_key"])
    if existing:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "DUPLICATE_MODULE", "message": f"模块 {data['module_key']} 已存在"},
        )

    module = PageModuleRegistry(
        id=uuid.uuid4(),
        page_key=data["page_key"],
        module_key=data["module_key"],
        parent_key=data.get("parent_key"),
        display_name=data["display_name"],
        icon=data.get("icon"),
        rule_kind=data.get("rule_kind"),
        sort_order=data.get("sort_order", 0),
        is_active=True,
        config_schema=data.get("config_schema"),
        meta=data.get("meta"),
        version=1,
    )
    db.add(module)
    _log_change(db, "page_module_registry", str(module.id), "create", None, _module_to_dict(module), user.id)
    db.commit()
    db.refresh(module)
    
    invalidate_modules_cache(data["page_key"])
    new_rev = _increment_ruleset_revision(db, user.id, f"create module {data['module_key']}")
    db.commit()
    broadcast_reload(new_rev)
    
    return module


def update_module(db: Session, user: User, module_id: str, data: dict) -> PageModuleRegistry:
    """更新模块（乐观锁）"""
    module = get_module(db, module_id)
    if not module:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="模块不存在")

    client_version = data.pop("version")
    if module.version != client_version:
        raise VersionConflictError(module.version, client_version)

    old_snapshot = _module_to_dict(module)

    for field in ("display_name", "icon", "rule_kind", "sort_order", "is_active", "config_schema", "meta"):
        if field in data and data[field] is not None:
            setattr(module, field, data[field])

    module.version += 1
    module.updated_at = datetime.now(timezone.utc)

    new_snapshot = _module_to_dict(module)
    _log_change(db, "page_module_registry", str(module.id), "update", old_snapshot, new_snapshot, user.id)
    db.commit()
    db.refresh(module)
    
    invalidate_modules_cache(module.page_key)
    new_rev = _increment_ruleset_revision(db, user.id, f"update module {module.module_key}")
    db.commit()
    broadcast_reload(new_rev)
    
    return module


def delete_module(db: Session, user: User, module_id: str) -> None:
    """删除模块（级联清理状态与草稿）"""
    module = get_module(db, module_id)
    if not module:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="模块不存在")

    old_snapshot = _module_to_dict(module)

    # 级联清理
    db.query(ModuleViewState).filter(
        and_(
            ModuleViewState.page_key == module.page_key,
            ModuleViewState.module_key == module.module_key,
        )
    ).delete(synchronize_session=False)
    db.query(ModuleFormDraft).filter(
        and_(
            ModuleFormDraft.page_key == module.page_key,
            ModuleFormDraft.module_key == module.module_key,
        )
    ).delete(synchronize_session=False)

    _log_change(db, "page_module_registry", str(module.id), "delete", old_snapshot, None, user.id)
    db.delete(module)
    
    invalidate_modules_cache(module.page_key)
    new_rev = _increment_ruleset_revision(db, user.id, f"delete module {module.module_key}")
    db.commit()
    broadcast_reload(new_rev)


def reorder_modules(db: Session, user: User, page_key: str, items: list[dict]) -> list[PageModuleRegistry]:
    """批量调整模块排序"""
    modules = list_modules(db, page_key, include_inactive=True)
    module_map = {m.module_key: m for m in modules}

    for item in items:
        m = module_map.get(item["module_key"])
        if m and m.sort_order != item["sort_order"]:
            old_snapshot = _module_to_dict(m)
            m.sort_order = item["sort_order"]
            m.updated_at = datetime.now(timezone.utc)
            new_snapshot = _module_to_dict(m)
            _log_change(db, "page_module_registry", str(m.id), "update", old_snapshot, new_snapshot, user.id)

    invalidate_modules_cache(page_key)
    new_rev = _increment_ruleset_revision(db, user.id, "reorder modules")
    db.commit()
    broadcast_reload(new_rev)
    return list_modules(db, page_key, include_inactive=True)


# ============================================================
# 视图状态
# ============================================================


def list_states(db: Session, user: User, page_key: str) -> list[ModuleViewState]:
    """批量获取当前用户在该页面所有模块的状态"""
    stmt = select(ModuleViewState).where(
        and_(
            ModuleViewState.user_id == user.id,
            ModuleViewState.page_key == page_key,
        )
    )
    return list(db.execute(stmt).scalars().all())


def get_state(db: Session, user: User, page_key: str, module_key: str) -> ModuleViewState | None:
    stmt = select(ModuleViewState).where(
        and_(
            ModuleViewState.user_id == user.id,
            ModuleViewState.page_key == page_key,
            ModuleViewState.module_key == module_key,
        )
    )
    return db.execute(stmt).scalar_one_or_none()


def upsert_state(db: Session, user: User, page_key: str, module_key: str,
                 state_data: dict, client_version: int,
                 change_type: str = "explicit") -> ModuleViewState:
    """视图状态整文档覆盖（PUT）"""
    module = _ensure_module_exists(db, page_key, module_key)
    state_data = validate_state(state_data, module.config_schema)

    state = get_state(db, user, page_key, module_key)

    if state is None:
        # 新建
        state = ModuleViewState(
            id=uuid.uuid4(),
            user_id=user.id,
            page_key=page_key,
            module_key=module_key,
            state_data=state_data,
            version=1,
        )
        db.add(state)
        _log_change(db, "module_view_state", str(state.id), "create", None, state_data, user.id, change_type)
        db.commit()
        db.refresh(state)
        invalidate_states_cache(page_key, str(user.id))
        return state

    # 更新（乐观锁）
    if state.version != client_version:
        raise VersionConflictError(state.version, client_version)

    old_data = dict(state.state_data) if state.state_data else {}
    state.state_data = state_data
    state.version += 1
    state.updated_at = datetime.now(timezone.utc)

    _log_change(db, "module_view_state", str(state.id), "update", old_data, state_data, user.id, change_type)
    db.commit()
    db.refresh(state)
    invalidate_states_cache(page_key, str(user.id))
    return state


def patch_state(db: Session, user: User, page_key: str, module_key: str,
                patch_data: dict, client_version: int,
                change_type: str = "explicit") -> ModuleViewState:
    """视图状态部分更新（PATCH, RFC 7396 JSON Merge Patch）

    客户端只发送变更字段，服务端合并。各字段独立 last-write-wins。
    """
    module = _ensure_module_exists(db, page_key, module_key)

    state = get_state(db, user, page_key, module_key)

    if state is None:
        # 新建（patch 等价于 upsert）
        state = ModuleViewState(
            id=uuid.uuid4(),
            user_id=user.id,
            page_key=page_key,
            module_key=module_key,
            state_data=patch_data,
            version=1,
        )
        db.add(state)
        _log_change(db, "module_view_state", str(state.id), "create", None, patch_data, user.id, change_type)
        db.commit()
        db.refresh(state)
        invalidate_states_cache(page_key, str(user.id))
        return state

    if state.version != client_version:
        raise VersionConflictError(state.version, client_version)

    old_data = dict(state.state_data) if state.state_data else {}

    # JSON Merge Patch (RFC 7396): null 值表示删除字段，其他值表示设置/覆盖
    merged = dict(old_data)
    for k, v in patch_data.items():
        if v is None:
            merged.pop(k, None)
        else:
            merged[k] = v

    state.state_data = merged
    state.version += 1
    state.updated_at = datetime.now(timezone.utc)

    # [修订4] 合并后校验
    merged = validate_state(merged, module.config_schema)
    state.state_data = merged

    changed_fields = {k: {"old": old_data.get(k), "new": v} for k, v in patch_data.items()}
    _log_change(db, "module_view_state", str(state.id), "update", old_data, merged, user.id, change_type,
                changed_fields=changed_fields)
    db.commit()
    db.refresh(state)
    invalidate_states_cache(page_key, str(user.id))
    return state


def delete_state(db: Session, user: User, page_key: str, module_key: str) -> None:
    """清除单模块状态（重置）"""
    state = get_state(db, user, page_key, module_key)
    if state:
        _log_change(db, "module_view_state", str(state.id), "delete", dict(state.state_data or {}), None, user.id)
        db.delete(state)
        db.commit()
        invalidate_states_cache(page_key, str(user.id))


# ============================================================
# 表单草稿
# ============================================================


def get_draft(db: Session, user: User, page_key: str, module_key: str,
              draft_type: str, target_id: str | None = None) -> ModuleFormDraft | None:
    """获取草稿（含 [修订3] 惰性校验）"""
    stmt = select(ModuleFormDraft).where(
        and_(
            ModuleFormDraft.user_id == user.id,
            ModuleFormDraft.page_key == page_key,
            ModuleFormDraft.module_key == module_key,
            ModuleFormDraft.draft_type == draft_type,
        )
    )
    if target_id:
        stmt = stmt.where(ModuleFormDraft.target_id == uuid.UUID(target_id))
    else:
        stmt = stmt.where(ModuleFormDraft.target_id.is_(None))

    draft = db.execute(stmt).scalar_one_or_none()
    if draft is None:
        return None

    # [修订3] 惰性校验：编辑草稿的 target_id 对象是否仍存在
    if draft.target_id is not None:
        if not _target_exists(db, draft.target_id):
            logger.info("孤儿草稿清理: draft_id=%s target_id=%s 已不存在", draft.id, draft.target_id)
            db.delete(draft)
            db.commit()
            return None

    return draft


def upsert_draft(db: Session, user: User, data: dict) -> ModuleFormDraft:
    """保存/更新草稿（乐观锁 + 部分唯一索引）"""
    page_key = data["page_key"]
    module_key = data["module_key"]
    draft_type = data["draft_type"]
    target_id_str = data.get("target_id")
    draft_data = data["draft_data"]
    client_version = data["version"]
    expires_at = data.get("expires_at")

    _ensure_module_exists(db, page_key, module_key)

    target_uuid = uuid.UUID(target_id_str) if target_id_str else None

    # 查找现有草稿
    stmt = select(ModuleFormDraft).where(
        and_(
            ModuleFormDraft.user_id == user.id,
            ModuleFormDraft.page_key == page_key,
            ModuleFormDraft.module_key == module_key,
            ModuleFormDraft.draft_type == draft_type,
        )
    )
    if target_uuid:
        stmt = stmt.where(ModuleFormDraft.target_id == target_uuid)
    else:
        stmt = stmt.where(ModuleFormDraft.target_id.is_(None))

    draft = db.execute(stmt).scalar_one_or_none()

    if draft is None:
        # 新建
        draft = ModuleFormDraft(
            id=uuid.uuid4(),
            user_id=user.id,
            page_key=page_key,
            module_key=module_key,
            draft_type=draft_type,
            target_id=target_uuid,
            draft_data=draft_data,
            version=1,
            expires_at=expires_at,
        )
        db.add(draft)
        _log_change(db, "module_form_draft", str(draft.id), "create", None, draft_data, user.id)
        db.commit()
        db.refresh(draft)
        return draft

    # 更新（乐观锁）
    if draft.version != client_version:
        raise VersionConflictError(draft.version, client_version)

    old_data = dict(draft.draft_data) if draft.draft_data else {}
    draft.draft_data = draft_data
    if "expires_at" in data:
        draft.expires_at = expires_at
    draft.version += 1
    draft.updated_at = datetime.now(timezone.utc)

    _log_change(db, "module_form_draft", str(draft.id), "update", old_data, draft_data, user.id)
    db.commit()
    db.refresh(draft)
    return draft


def delete_draft(db: Session, user: User, page_key: str, module_key: str,
                 draft_type: str, target_id: str | None = None) -> None:
    """删除草稿"""
    stmt = select(ModuleFormDraft).where(
        and_(
            ModuleFormDraft.user_id == user.id,
            ModuleFormDraft.page_key == page_key,
            ModuleFormDraft.module_key == module_key,
            ModuleFormDraft.draft_type == draft_type,
        )
    )
    if target_id:
        stmt = stmt.where(ModuleFormDraft.target_id == uuid.UUID(target_id))
    else:
        stmt = stmt.where(ModuleFormDraft.target_id.is_(None))

    draft = db.execute(stmt).scalar_one_or_none()
    if draft:
        _log_change(db, "module_form_draft", str(draft.id), "delete", dict(draft.draft_data or {}), None, user.id)
        db.delete(draft)
        db.commit()


# ============================================================
# 内部辅助
# ============================================================


def _ensure_module_exists(db: Session, page_key: str, module_key: str) -> PageModuleRegistry:
    """校验模块存在且 is_active=true，返回模块对象"""
    module = get_module_by_key(db, page_key, module_key)
    if not module:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail={"code": "MODULE_NOT_FOUND", "message": f"模块 {module_key} 不存在"},
        )
    if not module.is_active:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail={"code": "MODULE_INACTIVE", "message": f"模块 {module_key} 已停用"},
        )
    return module


def validate_state(state_data: dict, config_schema: dict | None) -> dict:
    """[修订4] Schema 校验：用 config_schema 验证 state_data 结构合法性

    追加-only 政策 + 宽容校验：
    - 新增必填字段缺失时填充默认值或 None，而非报错
    - 不删除已有字段（即使 schema 中不再定义）
    - 不校验类型严格性（保持宽松）
    """
    if not config_schema or not isinstance(config_schema, dict):
        return state_data

    properties = config_schema.get("properties", {})
    if not properties:
        return state_data

    result = dict(state_data) if state_data else {}

    for field, rule in properties.items():
        if field not in result:
            # 缺失字段：尝试填充默认值
            default_val = rule.get("default")
            if default_val is not None:
                result[field] = default_val
            elif rule.get("type") == "integer":
                result[field] = 0
            elif rule.get("type") == "boolean":
                result[field] = False
            elif rule.get("type") == "string":
                result[field] = ""
            elif rule.get("type") == "object":
                result[field] = {}
            # 其他类型或无 type：宽容跳过，不填充

    return result


def clean_expired_drafts(db: Session) -> int:
    """清理过期草稿，返回清理数量"""
    now = datetime.now(timezone.utc)
    stmt = select(ModuleFormDraft).where(
        and_(
            ModuleFormDraft.expires_at.is_not(None),
            ModuleFormDraft.expires_at < now,
        )
    )
    expired = db.execute(stmt).scalars().all()
    count = len(expired)
    for draft in expired:
        db.delete(draft)
    if count > 0:
        db.commit()
        logger.info("清理过期草稿: %d 条", count)
    return count


def clean_old_change_logs(db: Session, retention_days: int = 90, autosave_retention_days: int = 7) -> int:
    """[修订6] 清理超过保留期的变更日志，返回清理数量。
    针对 autosave 类型的日志设置更短的保留期（默认 7 天），防止高频写导致数据库快速膨胀。
    """
    from datetime import timedelta
    now = datetime.now(timezone.utc)
    
    # 1. 筛选过期的 autosave 日志
    autosave_cutoff = now - timedelta(days=autosave_retention_days)
    stmt_autosave = select(ConfigChangeLog).where(
        and_(
            ConfigChangeLog.change_type == "autosave",
            ConfigChangeLog.created_at < autosave_cutoff
        )
    )
    autosave_logs = db.execute(stmt_autosave).scalars().all()
    
    # 2. 筛选过期的其它日志 (包括 explicit)
    explicit_cutoff = now - timedelta(days=retention_days)
    stmt_explicit = select(ConfigChangeLog).where(
        and_(
            ConfigChangeLog.change_type != "autosave",
            ConfigChangeLog.created_at < explicit_cutoff
        )
    )
    explicit_logs = db.execute(stmt_explicit).scalars().all()
    
    all_expired = autosave_logs + explicit_logs
    count = len(all_expired)
    
    for log in all_expired:
        db.delete(log)
        
    if count > 0:
        db.commit()
        logger.info(
            "清理过期变更日志: %d 条 (autosave_retention=%d days, explicit_retention=%d days)",
            count, autosave_retention_days, retention_days
        )
    return count


def _target_exists(db: Session, target_id: uuid.UUID) -> bool:
    """惰性校验：target_id 对象是否仍存在

    检查最常见的目标表（unified_rule）。若未来草稿关联其他表，
    可通过 draft_type → table 映射扩展。
    """
    from ..models.models import UnifiedRule

    stmt = select(UnifiedRule.id).where(UnifiedRule.id == target_id)
    return db.execute(stmt).first() is not None


def _module_to_dict(module: PageModuleRegistry) -> dict:
    return {
        "page_key": module.page_key,
        "module_key": module.module_key,
        "display_name": module.display_name,
        "is_active": module.is_active,
        "sort_order": module.sort_order,
        "version": module.version,
    }


def _log_change(
    db: Session,
    table_name: str,
    record_id: str,
    action: str,
    old_value: dict | None,
    new_value: dict | None,
    operator_id: uuid.UUID,
    change_type: str = "explicit",
    changed_fields: dict | None = None,
    reason: str | None = None,
    version_before: int | None = None,
) -> None:
    """写入变更审计日志（在同一事务内）"""
    if change_type == "autosave":
        if changed_fields is None:
            changed_fields = {}
            old_dict = old_value if isinstance(old_value, dict) else {}
            new_dict = new_value if isinstance(new_value, dict) else {}
            all_keys = set(old_dict.keys()) | set(new_dict.keys())
            for k in all_keys:
                old_v = old_dict.get(k)
                new_v = new_dict.get(k)
                if old_v != new_v:
                    changed_fields[k] = {"old": old_v, "new": new_v}
        old_value = None
        new_value = None

    log = ConfigChangeLog(
        id=uuid.uuid4(),
        table_name=table_name,
        record_id=record_id,
        action=action,
        change_type=change_type,
        changed_fields=changed_fields,
        old_value=old_value,
        new_value=new_value,
        operator_id=operator_id,
        reason=reason,
        version_before=version_before,
    )
    db.add(log)
