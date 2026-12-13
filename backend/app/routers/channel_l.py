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

from ..core.data_access import require_report_access
from ..core.database import get_db
from ..core.llm_client import assert_llm_mode_allowed
from ..core.rbac import ROLE_HIERARCHY
from ..core.security import get_current_user, require_role
from ..models.models import AuditSkill, AuditSkillRun, AuditSkillVersion, User
from ..schemas.channel_l import (
    RollbackRequest,
    RunCreate,
    RunOut,
    SkillCreate,
    SkillListOut,
    SkillOut,
    SkillPatch,
    VersionCreate,
    VersionOut,
    VersionPatch,
)
from ..services import channel_l_runtime as rt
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


# ---- 按需运行辅助 ----


def _get_report_or_404(db: Session, user: User, report_id) -> None:
    """报告存在性与数据权限检查：不存在与无权访问统一归一化为 404（反枚举）。"""
    try:
        require_report_access(db, user, report_id)
    except HTTPException:
        raise _err(404, "NOT_FOUND", "报告不存在")


def _can_access_run(db: Session, user: User, run: AuditSkillRun) -> bool:
    """运行可见性：触发者 / rule_admin+ / 对该报告有数据权限的 auditor。"""
    if run.created_by is not None and str(run.created_by) == str(user.id):
        return True
    if _is_rule_admin(user):
        return True
    try:
        require_report_access(db, user, run.report_id)
    except HTTPException:
        return False
    return True


def _run_out(db: Session, run: AuditSkillRun, skill: AuditSkill | None = None) -> RunOut:
    if skill is None:
        skill = db.get(AuditSkill, run.skill_id)
    return RunOut(
        run_id=str(run.id),
        status=run.status,
        skill_id=str(run.skill_id),
        skill_version_id=str(run.skill_version_id),
        mode=skill.mode if skill is not None else "",
        report_id=str(run.report_id),
        trigger=run.trigger,
        progress=dict(run.progress or {}),
        result_summary=dict(run.result_summary or {}),
        error_message=run.error_message,
        attempt_count=run.attempt_count or 0,
        created_by=str(run.created_by) if run.created_by else None,
        created_at=run.created_at.isoformat() if run.created_at else None,
        started_at=run.started_at.isoformat() if run.started_at else None,
        finished_at=run.finished_at.isoformat() if run.finished_at else None,
    )


def _runs_out(db: Session, rows: list[AuditSkillRun]) -> list[RunOut]:
    skill_ids = {r.skill_id for r in rows}
    skills = (
        {s.id: s for s in db.query(AuditSkill).filter(AuditSkill.id.in_(skill_ids)).all()}
        if skill_ids
        else {}
    )
    return [_run_out(db, r, skills.get(r.skill_id)) for r in rows]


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
        ver = svc.patch_version(db, skill_id, version_id, body)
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
        ver = svc.rollback(db, skill_id, body.target_version_id)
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


# ---- 按需运行（执行 exclusively 在 channel_l_worker 进程，本路由绝不执行）----


@router.post(
    "/channel-l/runs",
    response_model=RunOut,
    status_code=status.HTTP_202_ACCEPTED,
)
async def create_run(
    body: RunCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("auditor")),
):
    """创建按需运行：永远 202 queued（绝不同步执行返回终态）。

    - skill_version_id（试用版本）仅 rule_admin+，其余角色传 → 403（路由层强制）；
    - 报告不存在与无权访问统一 404（反枚举）；
    - 同报告已有进行中运行 → 409 且 detail.active_run_id 指向该运行。
    """
    # 零 LLM 模式硬熔断：先于权限检查与写 queued 台账，绝不产生半副作用
    assert_llm_mode_allowed()
    if body.skill_version_id is not None and not _is_rule_admin(current_user):
        raise _err(403, "FORBIDDEN", "skill_version_id 仅 rule_admin 及以上可指定（试用版本）")
    _get_report_or_404(db, current_user, body.report_id)
    try:
        run = await rt.start_run(
            db,
            rt.StartRunRequest(
                report_id=body.report_id,
                skill_id=body.skill_id,
                slug=body.slug,
                skill_version_id=body.skill_version_id,
                issue_ids=body.issue_ids,
                persist=body.persist,
                trigger="api",
                created_by=str(current_user.id),
            ),
        )
    except rt.ChannelLOndemandDisabled as e:
        raise _err(403, "ONDEMAND_DISABLED", str(e))
    except rt.ChannelLConflict as e:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "CONFLICT", "message": str(e), "active_run_id": e.active_run_id},
        )
    except ValueError as e:
        raise _err(400, "VALIDATION_ERROR", str(e))
    return _run_out(db, run)


@router.get("/channel-l/runs/{run_id}", response_model=RunOut)
async def get_run(
    run_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("auditor")),
):
    """运行详情：触发者 / rule_admin+ / 对该报告有权的 auditor 可见；其余 404。"""
    run = await rt.get_run(db, str(run_id))
    if run is None or not _can_access_run(db, current_user, run):
        raise _err(404, "NOT_FOUND", "运行不存在")
    return _run_out(db, run)


@router.get("/channel-l/runs", response_model=list[RunOut])
async def list_runs(
    report_id: str | None = Query(None),
    status_filter: str | None = Query(None, alias="status"),
    limit: int = Query(50),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("auditor")),
):
    """运行列表：?report_id= 需报告数据权限（404 归一化）；?status= 过滤。

    无 report_id 时 rule_admin+ 全量可见，其余角色仅见本人触发的运行。
    """
    if report_id:
        _get_report_or_404(db, current_user, report_id)
        rows = await rt.list_runs(db, report_id=report_id, status=status_filter, limit=limit)
    elif _is_rule_admin(current_user):
        rows = await rt.list_runs(db, status=status_filter, limit=limit)
    else:
        # 先取满上限再按 created_by 过滤，保证过滤后仍有至多 limit 条
        rows = await rt.list_runs(db, status=status_filter, limit=500)
        uid = str(current_user.id)
        clamped = max(1, min(int(limit), 500))
        rows = [r for r in rows if str(r.created_by) == uid][:clamped]
    return _runs_out(db, rows)


@router.post("/channel-l/runs/{run_id}/cancel", response_model=RunOut)
async def cancel_run(
    run_id: uuid.UUID,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("auditor")),
):
    """取消运行：触发者或 rule_admin+；返回取消后或当前状态（幂等）。"""
    run = await rt.get_run(db, str(run_id))
    if run is None:
        raise _err(404, "NOT_FOUND", "运行不存在")
    is_owner = run.created_by is not None and str(run.created_by) == str(current_user.id)
    if not is_owner and not _is_rule_admin(current_user):
        # 不可见的运行不泄露存在性；可见但无权取消 → 403
        if _can_access_run(db, current_user, run):
            raise _err(403, "FORBIDDEN", "仅触发者或 rule_admin 及以上可取消运行")
        raise _err(404, "NOT_FOUND", "运行不存在")
    try:
        run = await rt.cancel_run(db, str(run_id), str(current_user.id))
    except ValueError:
        # cancel_run 的 ValueError 覆盖「不存在」与「已结束」两种；以 get_run
        # 复读区分（与路由层既有的 None-check 惯例一致，不做字符串匹配）：
        # 不存在（竞态删除）→ 404；已结束（终态竞态）→ 幂等返回当前状态
        run = await rt.get_run(db, str(run_id))
        if run is None:
            raise _err(404, "NOT_FOUND", "运行不存在")
    return _run_out(db, run)
