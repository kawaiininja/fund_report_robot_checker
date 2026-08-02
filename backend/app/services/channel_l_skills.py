"""Channel L 技能治理服务层 —— 状态机 + 事务的唯一入口

路由层保持薄（角色检查 + 解析 + 调用 + 错误映射）；本模块持有：
- 校验：与 Markdown 导入同源（channel_l_markdown.validate_payload），
  任何违规整包拒绝（ValueError → API 400，指明字段），绝不截断写入。
- 状态机（spec §3.4）：draft（唯一可编辑）→ try → published →
  superseded / rolled_back；无 try → draft；冻结版本的变更只能开新更高版本。
- 并发：publish / rollback / 新版本号分配在单事务内完成 ——
  先 SELECT ... FOR UPDATE 锁 audit_skill 行，锁内重读状态并校验目标合法性，
  不合法 → SkillConflict（API 409）。唯一约束 (skill_id, version) 为最终兜底。

SQLite 说明：SQLite 不支持 SELECT ... FOR UPDATE（SQLAlchemy 静默降级为普通
SELECT），测试库下锁为 no-op；单连接 StaticPool + 测试串行执行使其可接受。
PG 生产库下 FOR UPDATE 真实生效，提供行级互斥。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ..models.models import AuditSkill, AuditSkillVersion
from .channel_l_markdown import (
    SkillMarkdownPayload,
    export_skill_markdown,
    parse_skill_markdown,
    validate_payload,
)


class SkillNotFound(Exception):
    """技能或版本不存在（API 404）。"""


class SkillConflict(Exception):
    """状态机非法迁移 / 唯一约束冲突 / 归档只读（API 409）。"""


def _constraint_violated(e: IntegrityError, *, pg_name: str, sqlite_hint: str) -> bool:
    """IntegrityError 是否来自指定唯一约束。

    PG 从 orig.diag.constraint_name 取约束名精确匹配；SQLite 无 diag，
    退化为错误消息子串匹配（如 "UNIQUE constraint failed: audit_skill.slug"）。
    非预期约束（NOT NULL / FK 等）返回 False，由调用方 re-raise 不掩盖。
    """
    diag = getattr(getattr(e, "orig", None), "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if constraint_name is not None:
        return constraint_name == pg_name
    return sqlite_hint in str(e)


# 可发布状态：draft / try（superseded、rolled_back 只能经 rollback 回到 published）
_PUBLISHABLE_STATES = ("draft", "try")
# 可作为回滚目标的历史状态
_ROLLBACK_TARGET_STATES = ("published", "superseded", "rolled_back")


# ---------------------------------------------------------------------------
# 校验（与导入同源）
# ---------------------------------------------------------------------------
def _validate_content(
    *,
    slug: str,
    name: str,
    mode: str,
    description: str,
    system_prompt: str,
    user_prompt_template: str,
    config: dict,
    title: str | None = None,
    changelog: str | None = None,
) -> None:
    """整包校验；任何违规抛 ValueError（API 层映射 400，消息指明字段）。"""
    validate_payload(
        SkillMarkdownPayload(
            slug=slug,
            name=name,
            mode=mode,
            description=description,
            system_prompt=system_prompt,
            user_prompt_template=user_prompt_template,
            config=config or {},
            title=title,
            changelog=changelog,
        )
    )


# ---------------------------------------------------------------------------
# 查询
# ---------------------------------------------------------------------------
def get_skill(db: Session, skill_id: uuid.UUID) -> AuditSkill:
    skill = db.query(AuditSkill).filter(AuditSkill.id == skill_id).first()
    if skill is None:
        raise SkillNotFound("skill 不存在")
    return skill


def get_version(
    db: Session, skill_id: uuid.UUID, version_id: uuid.UUID
) -> AuditSkillVersion:
    ver = (
        db.query(AuditSkillVersion)
        .filter(
            AuditSkillVersion.id == version_id,
            AuditSkillVersion.skill_id == skill_id,
        )
        .first()
    )
    if ver is None:
        raise SkillNotFound("version 不存在")
    return ver


def list_skills(db: Session, *, status: str | None, include_all: bool) -> list[AuditSkill]:
    """include_all=False（auditor 视角）时强制只看 published，?status= 被忽略。"""
    q = db.query(AuditSkill).order_by(AuditSkill.created_at, AuditSkill.slug)
    if include_all:
        if status:
            q = q.filter(AuditSkill.status == status)
    else:
        q = q.filter(AuditSkill.status == "published")
    return q.all()


def list_versions(db: Session, skill_id: uuid.UUID) -> list[AuditSkillVersion]:
    return (
        db.query(AuditSkillVersion)
        .filter(AuditSkillVersion.skill_id == skill_id)
        .order_by(AuditSkillVersion.version)
        .all()
    )


# ---------------------------------------------------------------------------
# 技能 CRUD
# ---------------------------------------------------------------------------
def create_skill(db: Session, body, user_id: uuid.UUID | None) -> AuditSkill:
    """创建技能 + v1 draft；校验违规 → ValueError；slug 重复 → SkillConflict。"""
    title = body.title or "v1"
    _validate_content(
        slug=body.slug,
        name=body.name,
        mode=body.mode,
        description=body.description,
        system_prompt=body.system_prompt,
        user_prompt_template=body.user_prompt_template,
        config=body.config,
        title=title,
        changelog=body.changelog,
    )
    if db.query(AuditSkill).filter(AuditSkill.slug == body.slug).first() is not None:
        raise SkillConflict(f"slug {body.slug!r} 已存在")
    skill = AuditSkill(
        slug=body.slug,
        name=body.name,
        description=body.description,
        mode=body.mode,
        status="draft",
        created_by=user_id,
        updated_by=user_id,
    )
    db.add(skill)
    db.flush()  # 先拿 skill.id 供 v1 外键
    db.add(
        AuditSkillVersion(
            skill_id=skill.id,
            version=1,
            state="draft",
            title=title,
            system_prompt=body.system_prompt,
            user_prompt_template=body.user_prompt_template,
            config=body.config or {},
            changelog=body.changelog,
            created_by=user_id,
        )
    )
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        if not _constraint_violated(
            e, pg_name="audit_skill_slug_key", sqlite_hint="audit_skill.slug"
        ):
            raise
        raise SkillConflict(f"slug {body.slug!r} 已存在") from e
    db.refresh(skill)
    return skill


def patch_skill(db: Session, skill: AuditSkill, body, user_id: uuid.UUID | None) -> AuditSkill:
    """编辑 name/description/archive；mode 技能级固定（schema 层 extra=forbid 已拒绝）。"""
    if body.name is not None or body.description is not None:
        _validate_content(
            slug=skill.slug,
            name=body.name if body.name is not None else skill.name,
            mode=skill.mode,
            description=(
                body.description if body.description is not None else skill.description
            ),
            system_prompt="",
            user_prompt_template="",
            config={},
        )
        if body.name is not None:
            skill.name = body.name
        if body.description is not None:
            skill.description = body.description
    if body.archived is True:
        skill.status = "archived"  # 归档为单向终态（spec §3.4），archived=False 忽略
    skill.updated_by = user_id
    db.commit()
    db.refresh(skill)
    return skill


# ---------------------------------------------------------------------------
# 版本
# ---------------------------------------------------------------------------
def _lock_skill(db: Session, skill_id: uuid.UUID) -> AuditSkill:
    """SELECT ... FOR UPDATE 锁定技能行（SQLite 下降级为普通 SELECT，见模块 docstring）。"""
    skill = (
        db.query(AuditSkill)
        .filter(AuditSkill.id == skill_id)
        .with_for_update()
        .first()
    )
    if skill is None:
        raise SkillNotFound("skill 不存在")
    return skill


def _require_not_archived(skill: AuditSkill) -> None:
    if skill.status == "archived":
        raise SkillConflict("技能已归档，全部历史版本只读")


def create_version(db: Session, skill_id: uuid.UUID, body, user_id: uuid.UUID | None) -> AuditSkillVersion:
    """新 draft 版本：锁内取 max(version)+1；不改变既有 try 状态；归档 → 409。"""
    skill = _lock_skill(db, skill_id)
    _require_not_archived(skill)
    next_version = _next_version_hint(db, skill.id)
    title = body.title or f"v{next_version}"
    _validate_content(
        slug=skill.slug,
        name=skill.name,
        mode=skill.mode,
        description=skill.description,
        system_prompt=body.system_prompt,
        user_prompt_template=body.user_prompt_template,
        config=body.config,
        title=title,
        changelog=body.changelog,
    )
    ver = AuditSkillVersion(
        skill_id=skill.id,
        version=next_version,
        state="draft",
        title=title,
        system_prompt=body.system_prompt,
        user_prompt_template=body.user_prompt_template,
        config=body.config or {},
        changelog=body.changelog,
        created_by=user_id,
    )
    db.add(ver)
    try:
        db.commit()
    except IntegrityError as e:  # (skill_id, version) 唯一约束兜底并发
        db.rollback()
        if not _constraint_violated(
            e,
            pg_name="uq_audit_skill_version_skill_version",
            sqlite_hint="audit_skill_version.skill_id",
        ):
            raise
        raise SkillConflict("版本号分配冲突，请重试") from e
    db.refresh(ver)
    return ver


def _next_version_hint(db: Session, skill_id: uuid.UUID) -> int:
    current_max = (
        db.query(func.max(AuditSkillVersion.version))
        .filter(AuditSkillVersion.skill_id == skill_id)
        .scalar()
    )
    return (current_max or 0) + 1


def patch_version(
    db: Session, skill_id: uuid.UUID, version_id: uuid.UUID, body
) -> AuditSkillVersion:
    """draft 是唯一可编辑状态；其余 → 409。归档技能全部只读 → 409。

    并发：先 FOR UPDATE 锁技能行，锁内重读版本状态再提交 —— 与并发
    publish_version 互斥，避免"读时是 draft、提交时已 published"的 TOCTOU。
    """
    skill = _lock_skill(db, skill_id)
    _require_not_archived(skill)
    ver = get_version(db, skill.id, version_id)  # 锁内重读
    if ver.state != "draft":
        raise SkillConflict(f"版本状态 {ver.state} 不可编辑，仅 draft 可编辑")
    merged = {
        "title": body.title if body.title is not None else ver.title,
        "system_prompt": (
            body.system_prompt if body.system_prompt is not None else ver.system_prompt
        ),
        "user_prompt_template": (
            body.user_prompt_template
            if body.user_prompt_template is not None
            else ver.user_prompt_template
        ),
        "config": body.config if body.config is not None else ver.config,
        "changelog": body.changelog if body.changelog is not None else ver.changelog,
    }
    _validate_content(
        slug=skill.slug,
        name=skill.name,
        mode=skill.mode,
        description=skill.description,
        **merged,
    )
    for key, value in merged.items():
        setattr(ver, key, value)
    db.commit()
    db.refresh(ver)
    return ver


# ---------------------------------------------------------------------------
# 发布 / 回滚（单事务：锁技能行 → 锁内重读校验 → 更新双方 → 写指针）
# ---------------------------------------------------------------------------
def publish_version(db: Session, skill_id: uuid.UUID, version_id: uuid.UUID) -> AuditSkillVersion:
    skill = _lock_skill(db, skill_id)
    _require_not_archived(skill)
    # 锁内重读目标状态
    target = get_version(db, skill.id, version_id)
    if target.state not in _PUBLISHABLE_STATES:
        raise SkillConflict(f"版本状态 {target.state} 不可发布")
    # 发布门禁与创建/迭代同源校验：非法内容不得进入生产
    _validate_content(
        slug=skill.slug,
        name=skill.name,
        mode=skill.mode,
        description=skill.description,
        system_prompt=target.system_prompt,
        user_prompt_template=target.user_prompt_template,
        config=target.config,
        title=target.title,
        changelog=target.changelog,
    )

    now = datetime.now(timezone.utc)
    # 原生产版本 → superseded
    if skill.published_version_id is not None:
        prev = db.get(AuditSkillVersion, skill.published_version_id)
        if prev is not None and prev.state == "published":
            prev.state = "superseded"
    target.state = "published"
    target.published_at = now
    skill.published_version_id = target.id
    skill.status = "published"
    db.commit()
    db.refresh(target)
    return target


def rollback(db: Session, skill_id: uuid.UUID, target_version_id: uuid.UUID) -> AuditSkillVersion:
    """回滚：目标可为同技能任意 published/superseded/rolled_back 历史版本。

    目标 → published（published_at 刷新为回滚时间，changelog 记录
    "rollback from v{n}"）；被替换的当前 published → rolled_back。
    """
    skill = _lock_skill(db, skill_id)
    _require_not_archived(skill)
    target = get_version(db, skill.id, target_version_id)
    # 锁内重读：目标须为合法历史状态
    if target.state not in _ROLLBACK_TARGET_STATES:
        raise SkillConflict(f"版本状态 {target.state} 不是合法回滚目标")

    now = datetime.now(timezone.utc)
    current = None
    if skill.published_version_id is not None:
        current = db.get(AuditSkillVersion, skill.published_version_id)
    if current is not None and current.id == target.id:
        raise SkillConflict("目标版本已是当前发布版本")
    if current is not None and current.state == "published":
        current.state = "rolled_back"
        note = f"rollback from v{current.version}"
        target.changelog = f"{target.changelog}\n{note}" if target.changelog else note
    target.state = "published"
    target.published_at = now
    skill.published_version_id = target.id
    skill.status = "published"
    db.commit()
    db.refresh(target)
    return target


# ---------------------------------------------------------------------------
# 导入 / 导出
# ---------------------------------------------------------------------------
def import_skill(db: Session, text: str, user_id: uuid.UUID | None) -> AuditSkill:
    """Markdown 导入：解析+校验任一步失败整包拒绝（ValueError），无部分写入。"""
    payload = parse_skill_markdown(text)  # 内含 validate_payload
    existing = db.query(AuditSkill).filter(AuditSkill.slug == payload.slug).first()
    if existing is not None:
        raise SkillConflict(f"slug {payload.slug!r} 已存在")
    skill = AuditSkill(
        slug=payload.slug,
        name=payload.name,
        description=payload.description,
        mode=payload.mode,
        status="draft",
        created_by=user_id,
        updated_by=user_id,
    )
    db.add(skill)
    db.flush()
    db.add(
        AuditSkillVersion(
            skill_id=skill.id,
            version=1,
            state="draft",
            title="v1",
            system_prompt=payload.system_prompt,
            user_prompt_template=payload.user_prompt_template,
            config=payload.config,
            created_by=user_id,
        )
    )
    try:
        db.commit()
    except IntegrityError as e:
        db.rollback()
        if not _constraint_violated(
            e, pg_name="audit_skill_slug_key", sqlite_hint="audit_skill.slug"
        ):
            raise
        raise SkillConflict(f"slug {payload.slug!r} 已存在") from e
    db.refresh(skill)
    return skill


def export_skill(
    db: Session, skill: AuditSkill, version_id: uuid.UUID | None
) -> str:
    """导出 Markdown；缺省导出 published 版本（无 published → 409）。"""
    if version_id is not None:
        ver = get_version(db, skill.id, version_id)
    else:
        if skill.published_version_id is None:
            raise SkillConflict("技能无 published 版本，请指定 version_id")
        ver = db.get(AuditSkillVersion, skill.published_version_id)
        if ver is None:
            raise SkillConflict("技能无 published 版本，请指定 version_id")
    return export_skill_markdown(skill, ver)
