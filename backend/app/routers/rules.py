"""规则管理路由"""

import uuid
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import get_current_user, require_role
from ..models.models import Rule, User
from ..schemas.rule import (
    RuleOut, RuleListOut, RuleCreate,
    UnifiedRuleOut, UnifiedRuleListOut, RuleCategoryTreeOut, RuleCategoryNode,
    UnifiedRuleDetailOut, ExtractionRuleDetail, ClassificationRuleDetail,
    ReconciliationRuleDetail, RuleVersionOut, RuleVersionListOut, RuleApprovalOut,
)
from ..services.audit_logger import log_action
from ..services.rule_registry_service import (
    list_aggregated_rules, get_category_tree,
)

router = APIRouter()


def _rule_to_out(r: Rule) -> RuleOut:
    """ORM 对象 → 输出 DTO"""
    return RuleOut(
        id=str(r.id),
        parent_id=str(r.parent_id) if r.parent_id else None,
        category=r.category,
        code=r.code,
        name=r.name,
        description=r.description,
        expression=r.expression,
        severity=r.severity,
        enabled=r.enabled,
        created_at=r.created_at.isoformat() if r.created_at else None,
    )


@router.get("/rules", response_model=RuleListOut)
async def list_rules(
    category: str | None = None,
    enabled: bool | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取规则列表（旧 Rule 表，deprecated，保留兼容）。

    新接口请用 GET /rules/unified。
    """
    query = db.query(Rule)
    if category:
        query = query.filter(Rule.category == category)
    if enabled is not None:
        query = query.filter(Rule.enabled == enabled)

    total = query.count()
    items = query.order_by(Rule.code).offset((page - 1) * page_size).limit(page_size).all()

    return RuleListOut(
        total=total,
        page=page,
        page_size=page_size,
        items=[_rule_to_out(r) for r in items],
    )


@router.get("/rules/unified", response_model=UnifiedRuleListOut)
async def list_unified_rules(
    category_code: str | None = None,
    rule_kind: str | None = None,
    source: str | None = None,
    enabled: bool | None = None,
    search: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """统一规则列表 —— 聚合四来源（UnifiedRule/Rule/RuleConfig/Python/UFA）为统一视图。

    支持按分类树节点 code、rule_kind、source、enabled、search(名称/编号模糊) 过滤，返回真实计数。
    """
    items, total = list_aggregated_rules(
        db,
        category_code=category_code,
        rule_kind=rule_kind,
        source=source,
        enabled=enabled,
        search=search,
        page=page,
        page_size=page_size,
    )
    return UnifiedRuleListOut(
        total=total,
        page=page,
        page_size=page_size,
        items=[
            UnifiedRuleOut(
                id=r.id,
                category_id=r.category_id,
                category_code=r.category_code,
                rule_kind=r.rule_kind,
                code=r.code,
                name=r.name,
                description=r.description,
                severity=r.severity,
                enabled=r.enabled,
                status=r.status,
                source=r.source,
                engine_type=r.engine_type,
                engine_ref=r.engine_ref,
                priority=r.priority,
                source_fingerprint=r.source_fingerprint,
                current_version_id=r.current_version_id,
                created_at=r.created_at,
            )
            for r in items
        ],
    )


@router.get("/rule-categories", response_model=RuleCategoryTreeOut)
async def get_rule_categories(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取分类树（动态加载，含各节点真实规则计数）。

    前端替代硬编码 ruleCategories，计数由服务端聚合四来源返回。
    """
    tree = get_category_tree(db)
    return RuleCategoryTreeOut(
        total=tree["total"],
        nodes=[RuleCategoryNode(**n) for n in tree["nodes"]],
    )


@router.get("/rules/workers")
async def list_workers(
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """查看所有 worker 的 revision 与心跳状态（admin）。"""
    from ..services.worker_sync_service import get_workers_status, get_target_revision, check_worker_revision_consistency

    target = get_target_revision(db)
    consistency = check_worker_revision_consistency(db, target)
    return {
        "target_revision": target,
        "all_consistent": consistency["all_consistent"],
        "active_count": consistency["active_count"],
        "consistent_count": consistency["consistent_count"],
        "inconsistent_workers": consistency["inconsistent_workers"],
        "workers": get_workers_status(db),
    }


@router.get("/rules/unified/{rule_id}", response_model=UnifiedRuleDetailOut)
async def get_unified_rule_detail(
    rule_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取统一规则详情（含子表扩展字段 extraction/classification）。

    支持 DB UnifiedRule 表的规则。旧 Rule 表规则返回基础字段无子表扩展。
    """
    from ..models.models import (
        UnifiedRule, ExtractionRule as ExtractionRuleModel,
        ClassificationRule as ClassificationRuleModel, RuleCategory,
    )

    ur = db.query(UnifiedRule).filter(UnifiedRule.id == rule_id).first()
    if ur is None:
        # 尝试按 code 查找（前端可能传 code 而非 UUID）
        ur = db.query(UnifiedRule).filter(UnifiedRule.code == rule_id).first()
    if ur is None:
        raise HTTPException(status_code=404, detail={"code": "RULE_NOT_FOUND", "message": "规则不存在"})

    cat_code = None
    if ur.category_id:
        cat = db.query(RuleCategory).filter(RuleCategory.id == ur.category_id).first()
        if cat:
            cat_code = cat.code

    extraction_detail = None
    classification_detail = None
    reconciliation_detail = None

    if ur.rule_kind == "extraction":
        sub = db.query(ExtractionRuleModel).filter(ExtractionRuleModel.rule_id == ur.id).first()
        if sub:
            cols = sub.column_names.get("columns", []) if sub.column_names else []
            extraction_detail = ExtractionRuleDetail(
                report_type=sub.report_type,
                table_name=sub.table_name,
                total_cols=sub.total_cols,
                item_col=sub.item_col,
                data_start_col=sub.data_start_col,
                item_start_row=sub.item_start_row,
                column_names=cols,
                split_col=sub.split_col,
                split_keyword=sub.split_keyword,
                share_count=sub.share_count,
            )
    elif ur.rule_kind == "classification":
        sub = db.query(ClassificationRuleModel).filter(ClassificationRuleModel.rule_id == ur.id).first()
        if sub:
            kws = sub.keywords.get("all", []) if sub.keywords else []
            classification_detail = ClassificationRuleDetail(
                classify_target=sub.classify_target,
                keywords=kws,
                output_value=sub.output_value,
                priority=sub.priority,
                production_enabled=sub.production_enabled,
            )
    elif ur.rule_kind == "reconciliation":
        from ..models.models import ReconciliationRule as ReconRuleModel
        sub = db.query(ReconRuleModel).filter(ReconRuleModel.rule_id == ur.id).first()
        if sub:
            reconciliation_detail = ReconciliationRuleDetail(
                recon_scope=sub.recon_scope,
                formula=sub.formula,
                raw_formula=sub.raw_formula,
                problem_type=sub.problem_type,
                rule_sheet=sub.rule_sheet,
                rule_no=sub.rule_no,
                remark=sub.remark,
            )

    return UnifiedRuleDetailOut(
        id=str(ur.id),
        category_id=str(ur.category_id) if ur.category_id else None,
        category_code=cat_code,
        rule_kind=ur.rule_kind,
        code=ur.code,
        name=ur.name,
        description=ur.description,
        severity=ur.severity,
        enabled=ur.enabled,
        status=ur.status,
        source=ur.source,
        engine_type=ur.engine_type,
        engine_ref=ur.engine_ref,
        priority=ur.priority,
        source_fingerprint=ur.source_fingerprint,
        current_version_id=str(ur.current_version_id) if ur.current_version_id else None,
        created_at=ur.created_at.isoformat() if ur.created_at else None,
        extraction_detail=extraction_detail,
        classification_detail=classification_detail,
        reconciliation_detail=reconciliation_detail,
    )


@router.post("/rules/{rule_id}/test")
async def test_rule(
    rule_id: str,
    body: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin", "reviewer", "auditor")),
):
    """单规则测试（auditor，传样例数据，仅写 rule_execution_log(test)，不写 issue）。"""
    from ..services.rule_execution_dispatcher import RuleExecutionDispatcher
    from ..services.rule_models import RuleContext
    from ..models.models import UnifiedRule

    rule = db.query(UnifiedRule).filter(UnifiedRule.id == rule_id).first()
    if rule is None:
        rule = db.query(UnifiedRule).filter(UnifiedRule.code == rule_id).first()
    if rule is None:
        raise HTTPException(status_code=404, detail={"code": "RULE_NOT_FOUND", "message": "规则不存在"})

    sample_input = body.get("sample_input", {})
    sections = sample_input.get("sections", [])
    report_type = sample_input.get("report_type", "")

    ctx = RuleContext(
        report_id="",
        report_type=report_type,
        sections=sections,
    )

    dispatcher = RuleExecutionDispatcher()
    result = dispatcher.execute(db, rule, ctx, mode="test", request_id=f"test-{rule.code}")

    return {
        "rule_id": str(rule.id),
        "rule_code": rule.code,
        "status": result.status,
        "issue_candidates": [
            {
                "rule_code": i.rule_code,
                "severity": i.severity,
                "section_id": i.section_id,
                "title": i.title,
                "description": i.description,
            }
            for i in result.issue_candidates
        ],
        "duration_ms": result.duration_ms,
        "result_hash": result.result_hash,
        "error_code": result.error_code,
        "error_message": result.error_message,
    }


@router.post("/rules/{rule_id}/dry-run")
async def dry_run_rule(
    rule_id: str,
    body: dict,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin", "reviewer")),
):
    """对指定报告 dry-run（reviewer，读取真实报告数据，仅写执行日志，不写 issue）。"""
    from ..services.rule_execution_dispatcher import RuleExecutionDispatcher
    from ..services.rule_models import RuleContext
    from ..models.models import UnifiedRule, Report

    rule = db.query(UnifiedRule).filter(UnifiedRule.id == rule_id).first()
    if rule is None:
        rule = db.query(UnifiedRule).filter(UnifiedRule.code == rule_id).first()
    if rule is None:
        raise HTTPException(status_code=404, detail={"code": "RULE_NOT_FOUND", "message": "规则不存在"})

    report_id = body.get("report_id", "")
    if not report_id:
        raise HTTPException(status_code=422, detail={"code": "REPORT_ID_REQUIRED", "message": "dry-run 需指定 report_id"})

    report = db.query(Report).filter(Report.id == report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})

    # 构建上下文（从报告内容提取 sections）
    sections = []
    if report.parsed_structure and "document_tree" in report.parsed_structure:
        for node in report.parsed_structure["document_tree"]:
            sections.append({
                "id": node.get("id", ""),
                "title": node.get("title", ""),
                "content": report.raw_text or "",
            })

    ctx = RuleContext(
        report_id=str(report.id),
        report_type=report.report_type,
        sections=sections,
    )

    dispatcher = RuleExecutionDispatcher()
    result = dispatcher.execute(db, rule, ctx, mode="dry_run", request_id=f"dryrun-{rule.code}-{report.id}")

    return {
        "rule_id": str(rule.id),
        "rule_code": rule.code,
        "report_id": str(report.id),
        "status": result.status,
        "issue_candidates": [
            {
                "rule_code": i.rule_code,
                "severity": i.severity,
                "section_id": i.section_id,
                "title": i.title,
                "description": i.description,
            }
            for i in result.issue_candidates
        ],
        "duration_ms": result.duration_ms,
        "result_hash": result.result_hash,
        "error_code": result.error_code,
        "error_message": result.error_message,
    }


@router.get("/rules/{rule_id}/versions", response_model=RuleVersionListOut)
async def list_rule_versions(
    rule_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin", "reviewer", "auditor")),
):
    """获取规则版本历史列表（reviewer 及以上）。"""
    from ..services.rule_version_service import list_versions

    # 支持 UUID 或 code
    from ..models.models import UnifiedRule
    rule = db.query(UnifiedRule).filter(UnifiedRule.id == rule_id).first()
    if rule is None:
        rule = db.query(UnifiedRule).filter(UnifiedRule.code == rule_id).first()
    if rule is None:
        raise HTTPException(status_code=404, detail={"code": "RULE_NOT_FOUND", "message": "规则不存在"})

    versions = list_versions(db, rule.id)
    return RuleVersionListOut(
        rule_id=str(rule.id),
        versions=[
            RuleVersionOut(
                id=str(v.id),
                rule_id=str(v.rule_id),
                version_no=v.version_no,
                snapshot=v.snapshot,
                change_summary=v.change_summary,
                changed_fields=v.changed_fields or [],
                created_at=v.created_at.isoformat() if v.created_at else None,
                created_by=str(v.created_by) if v.created_by else None,
            )
            for v in versions
        ],
    )


@router.post("/rules/{rule_id}/versions/{version_id}/rollback")
async def rollback_rule(
    rule_id: str,
    version_id: str,
    body: dict,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin")),
):
    """回滚到指定版本（admin，需填写原因）。"""
    from ..services.rule_version_service import rollback_to_version
    from ..models.models import UnifiedRule

    rule = db.query(UnifiedRule).filter(UnifiedRule.id == rule_id).first()
    if rule is None:
        rule = db.query(UnifiedRule).filter(UnifiedRule.code == rule_id).first()
    if rule is None:
        raise HTTPException(status_code=404, detail={"code": "RULE_NOT_FOUND", "message": "规则不存在"})

    reason = body.get("reason", "")
    if not reason.strip():
        raise HTTPException(status_code=422, detail={"code": "REASON_REQUIRED", "message": "回滚必须填写原因"})

    try:
        rule, new_version, approval = rollback_to_version(
            db, rule.id, uuid.UUID(version_id),
            requested_by=current_user.id,
            reason=reason,
        )
    except ValueError as e:
        raise HTTPException(status_code=422, detail={"code": "ROLLBACK_FAILED", "message": str(e)})

    log_action(db, user_id=current_user.id, action="rollback_rule", target_type="rule",
               target_id=str(rule.id), new_value={"version_id": str(new_version.id), "reason": reason},
               ip_address=request.client.host if request.client else None)

    return {
        "rule_id": str(rule.id),
        "new_version_id": str(new_version.id),
        "version_no": new_version.version_no,
        "approval_id": str(approval.id),
    }


@router.get("/rules/{rule_id}/approvals", response_model=list[RuleApprovalOut])
async def list_rule_approvals(
    rule_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin", "reviewer")),
):
    """获取规则审批记录（reviewer 及以上）。"""
    from ..services.rule_version_service import list_approvals
    from ..models.models import UnifiedRule

    rule = db.query(UnifiedRule).filter(UnifiedRule.id == rule_id).first()
    if rule is None:
        rule = db.query(UnifiedRule).filter(UnifiedRule.code == rule_id).first()
    if rule is None:
        raise HTTPException(status_code=404, detail={"code": "RULE_NOT_FOUND", "message": "规则不存在"})

    approvals = list_approvals(db, rule.id)
    return [
        RuleApprovalOut(
            id=str(a.id),
            rule_id=str(a.rule_id),
            target_version_id=str(a.target_version_id) if a.target_version_id else None,
            action=a.action,
            status=a.status,
            requested_by=str(a.requested_by) if a.requested_by else None,
            approved_by=str(a.approved_by) if a.approved_by else None,
            reason=a.reason,
            created_at=a.created_at.isoformat() if a.created_at else None,
            decided_at=a.decided_at.isoformat() if a.decided_at else None,
        )
        for a in approvals
    ]


@router.get("/rules/{rule_id}", response_model=RuleOut)
async def get_rule(
    rule_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    """获取规则详情"""
    r = db.query(Rule).filter(Rule.id == rule_id).first()
    if not r:
        raise HTTPException(status_code=404, detail={"code": "RULE_NOT_FOUND", "message": "规则不存在"})
    return _rule_to_out(r)


@router.post("/rules", response_model=RuleOut)
async def create_rule(
    body: RuleCreate,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """新建规则（仅管理员/规则管理员）"""
    existing = db.query(Rule).filter(Rule.code == body.code).first()
    if existing:
        raise HTTPException(status_code=409, detail={"code": "DUPLICATE_CODE", "message": f"规则编码 {body.code} 已存在"})

    r = Rule(
        parent_id=uuid.UUID(body.parent_id) if body.parent_id else None,
        category=body.category,
        code=body.code,
        name=body.name,
        description=body.description,
        expression=body.expression,
        severity=body.severity,
    )
    db.add(r)

    log_action(db, user_id=current_user.id, action="create_rule", target_type="rule",
               target_id=str(r.id), new_value={"code": body.code, "name": body.name},
               ip_address=request.client.host if request.client else None)

    db.commit()
    db.refresh(r)
    return _rule_to_out(r)


@router.patch("/rules/{rule_id}/toggle")
async def toggle_rule(
    rule_id: str,
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """启用/禁用规则"""
    r = db.query(Rule).filter(Rule.id == rule_id).first()
    if not r:
        raise HTTPException(status_code=404, detail={"code": "RULE_NOT_FOUND", "message": "规则不存在"})

    old_enabled = r.enabled
    r.enabled = not r.enabled

    log_action(db, user_id=current_user.id, action="toggle_rule", target_type="rule",
               target_id=str(r.id), old_value={"enabled": old_enabled}, new_value={"enabled": r.enabled},
               ip_address=request.client.host if request.client else None)

    db.commit()
    return {"id": str(r.id), "enabled": r.enabled}


@router.get("/rules/ufa/status")
async def ufa_rules_status(
    current_user: User = Depends(require_role("admin", "rule_admin", "auditor")),
):
    """查看 UFA Excel 规则加载状态。"""
    from ..services.ufa.rules_manager import get_ufa_rules_manager

    return get_ufa_rules_manager().status()


@router.post("/rules/ufa-reload")
async def ufa_rules_reload(
    request: Request,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    """热重载 UFA Excel 勾稽/提取/基金规则并重新预编译 AST。"""
    from ..services.ufa.rules_manager import get_ufa_rules_manager

    manager = get_ufa_rules_manager()
    result = manager.reload()

    log_action(
        db,
        user_id=current_user.id,
        action="ufa_rules_reload",
        target_type="system",
        target_id="ufa_rules",
        new_value={
            "rules_dir": result.get("rules_dir"),
            "parse_errors": len(result.get("parse_errors", [])),
            "reconciliation_current": result.get("reconciliation_current"),
        },
        ip_address=request.client.host if request.client else None,
    )
    db.commit()

    if not result.get("success"):
        raise HTTPException(status_code=422, detail={
            "code": "UFA_RULES_RELOAD_PARTIAL",
            "message": "UFA 规则已重载，但存在加载警告或公式预编译错误",
            "result": result,
        })
    return result
