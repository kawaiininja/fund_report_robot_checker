"""Channel L 技能治理 API（spec §6.1）—— 薄路由：角色检查 + 解析 + 调 service + 错误映射

错误映射：ValueError → 400（消息指明违规字段，与 Markdown 导入同源校验）；
SkillNotFound → 404；SkillConflict → 409。
可见性：auditor 仅见 published 技能；非 published 详情对 auditor 返回 404（不可枚举）。
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from fastapi.responses import PlainTextResponse
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.rbac import ROLE_HIERARCHY
from ..core.security import get_current_user, require_role
from ..models.models import AuditSkill, AuditSkillVersion, User
from ..schemas.channel_l import (
    RollbackRequest,
    SkillCreate,
    SkillListOut,
    SkillOut,
    SkillPatch,
    VersionCreate,
    VersionOut,
    VersionPatch,
)
from ..services import channel_l_skills as svc

router = APIRouter()
logger = logging.getLogger(__name__)

_RULE_ADMIN_LEVEL = ROLE_HIERARCHY["rule_admin"]


def _err(status_code: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status_code, detail={"code": code, "message": message})


def _is_rule_admin(user: User) -> bool:
    return ROLE_HIERARCHY.get(user.role, 0) >= _RULE_ADMIN_LEVEL


# ---- DTO 转换 ----


def _skill_out(row: AuditSkill) -> SkillOut:
    return SkillOut(
        id=str(row.id),
        slug=row.slug,
        name=row.name,
        description=row.description,
        mode=row.mode,
        status=row.status,
        published_version_id=(
            str(row.published_version_id) if row.published_version_id else None
        ),
        created_at=row.created_at.isoformat() if row.created_at else None,
        updated_at=row.updated_at.isoformat() if row.updated_at else None,
    )


def _version_out(row: AuditSkillVersion) -> VersionOut:
    return VersionOut(
        id=str(row.id),
        skill_id=str(row.skill_id),
        version=row.version,
        state=row.state,
        title=row.title,
        system_prompt=row.system_prompt,
        user_prompt_template=row.user_prompt_template,
        config=dict(row.config or {}),
        changelog=row.changelog,
        published_at=row.published_at.isoformat() if row.published_at else None,
        created_at=row.created_at.isoformat() if row.created_at else None,
    )


def _map_service_errors(e: Exception) -> HTTPException:
    if isinstance(e, svc.SkillNotFound):
        return _err(404, "NOT_FOUND", str(e))
    if isinstance(e, svc.SkillConflict):
        return _err(409, "CONFLICT", str(e))
    if isinstance(e, ValueError):
        return _err(400, "VALIDATION_ERROR", str(e))
    raise e  # pragma: no cover


# ---- 技能 ----


@router.get("/channel-l/skills", response_model=SkillListOut)
async def list_skills(
    status_filter: str | None = Query(None, alias="status"),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("auditor")),
):
    """技能列表：auditor 仅见 published；rule_admin+ 可用 ?status= 过滤。"""
    rows = svc.list_skills(
        db, status=status_filter, include_all=_is_rule_admin(current_user)
    )
    return SkillListOut(total=len(rows), items=[_skill_out(r) for r in rows])


@router.post(
    "/channel-l/skills",
    response_model=SkillOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_skill(
    body: SkillCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """创建技能 + v1 draft；校验与 Markdown 导入同源，违规整包拒绝（400 指明字段）。"""
    try:
        skill = svc.create_skill(db, body, current_user.id)
    except (ValueError, svc.SkillNotFound, svc.SkillConflict) as e:
        raise _map_service_errors(e)
    return _skill_out(skill)


# /skills/import 须先于 /skills/{skill_id} 注册，避免 "import" 被当作路径参数
@router.post(
    "/channel-l/skills/import",
    response_model=SkillOut,
    status_code=status.HTTP_201_CREATED,
)
async def import_skill(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """Markdown 导入：支持 text 请求体或 multipart 文件；校验失败 400，无部分写入。"""
    content_type = request.headers.get("content-type", "")
    if content_type.startswith("multipart/form-data"):
        form = await request.form()
        upload = form.get("file")
        if upload is None:
            raise _err(400, "VALIDATION_ERROR", "file: multipart 缺少文件字段")
        raw = await upload.read()
    else:
        raw = await request.body()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as e:
        raise _err(400, "VALIDATION_ERROR", f"markdown: 非 UTF-8 编码（{e}）")
    try:
        skill = svc.import_skill(db, text, current_user.id)
    except (ValueError, svc.SkillNotFound, svc.SkillConflict) as e:
        raise _map_service_errors(e)
    return _skill_out(skill)


@router.get("/channel-l/skills/{skill_id}", response_model=SkillOut)
async def get_skill(
    skill_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("auditor")),
):
    """技能详情；非 published 对 auditor 返回 404（不可枚举）。"""
    try:
        skill = svc.get_skill(db, skill_id)
    except (ValueError, svc.SkillNotFound, svc.SkillConflict) as e:
        raise _map_service_errors(e)
    if skill.status != "published" and not _is_rule_admin(current_user):
        raise _err(404, "NOT_FOUND", "skill 不存在")
    return _skill_out(skill)


@router.patch("/channel-l/skills/{skill_id}", response_model=SkillOut)
async def patch_skill(
    skill_id: uuid.UUID,
    body: SkillPatch,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """编辑 name/description/archive；mode 技能级固定不可变。"""
    try:
        skill = svc.patch_skill(db, svc.get_skill(db, skill_id), body, current_user.id)
    except (ValueError, svc.SkillNotFound, svc.SkillConflict) as e:
        raise _map_service_errors(e)
    return _skill_out(skill)


# ---- 版本 ----


@router.get("/channel-l/skills/{skill_id}/versions", response_model=list[VersionOut])
async def list_versions(
    skill_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    try:
        svc.get_skill(db, skill_id)
        rows = svc.list_versions(db, skill_id)
    except (ValueError, svc.SkillNotFound, svc.SkillConflict) as e:
        raise _map_service_errors(e)
    return [_version_out(r) for r in rows]


@router.post(
    "/channel-l/skills/{skill_id}/versions",
    response_model=VersionOut,
    status_code=status.HTTP_201_CREATED,
)
async def create_version(
    skill_id: uuid.UUID,
    body: VersionCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """新 draft 版本（next version number）；不改变既有 try 状态。"""
    try:
        ver = svc.create_version(db, skill_id, body, current_user.id)
    except (ValueError, svc.SkillNotFound, svc.SkillConflict) as e:
        raise _map_service_errors(e)
    return _version_out(ver)


@router.get(
    "/channel-l/skills/{skill_id}/versions/{version_id}", response_model=VersionOut
)
async def get_version(
    skill_id: uuid.UUID,
    version_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("auditor")),
):
    """版本详情：rule_admin+ 任意；auditor+ 仅 published 版本（其余 404 不可枚举）。"""
    try:
        ver = svc.get_version(db, skill_id, version_id)
    except (ValueError, svc.SkillNotFound, svc.SkillConflict) as e:
        raise _map_service_errors(e)
    if ver.state != "published" and not _is_rule_admin(current_user):
        raise _err(404, "NOT_FOUND", "version 不存在")
    return _version_out(ver)


@router.patch(
    "/channel-l/skills/{skill_id}/versions/{version_id}", response_model=VersionOut
)
async def patch_version(
    skill_id: uuid.UUID,
    version_id: uuid.UUID,
    body: VersionPatch,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """编辑版本内容：draft 是唯一可编辑状态，其余 → 409。"""
    try:
        ver = svc.patch_version(db, svc.get_version(db, skill_id, version_id), body)
    except (ValueError, svc.SkillNotFound, svc.SkillConflict) as e:
        raise _map_service_errors(e)
    return _version_out(ver)


@router.post(
    "/channel-l/skills/{skill_id}/versions/{version_id}/publish",
    response_model=VersionOut,
)
async def publish_version(
    skill_id: uuid.UUID,
    version_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """发布：目标 → published；原生产版本 → superseded；单事务（FOR UPDATE 锁技能行）。"""
    try:
        ver = svc.publish_version(db, skill_id, version_id)
    except (ValueError, svc.SkillNotFound, svc.SkillConflict) as e:
        raise _map_service_errors(e)
    return _version_out(ver)


@router.post("/channel-l/skills/{skill_id}/rollback", response_model=VersionOut)
async def rollback_skill(
    skill_id: uuid.UUID,
    body: RollbackRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """回滚到任意历史 published/superseded/rolled_back 版本；被替换版本 → rolled_back。"""
    try:
        target_id = uuid.UUID(body.target_version_id)
    except ValueError:
        raise _err(400, "VALIDATION_ERROR", "target_version_id: 非法 UUID")
    try:
        ver = svc.rollback(db, skill_id, target_id)
    except (ValueError, svc.SkillNotFound, svc.SkillConflict) as e:
        raise _map_service_errors(e)
    return _version_out(ver)


@router.get("/channel-l/skills/{skill_id}/export", response_class=PlainTextResponse)
async def export_skill(
    skill_id: uuid.UUID,
    version_id: uuid.UUID | None = Query(None),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("rule_admin")),
):
    """导出 Markdown；?version_id= 可选，缺省导出 published 版本。"""
    try:
        text = svc.export_skill(db, svc.get_skill(db, skill_id), version_id)
    except (ValueError, svc.SkillNotFound, svc.SkillConflict) as e:
        raise _map_service_errors(e)
    return PlainTextResponse(text, media_type="text/markdown; charset=utf-8")
