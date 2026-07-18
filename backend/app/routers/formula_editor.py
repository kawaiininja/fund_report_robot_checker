"""公式编辑器 API（模块迁移方案 V2 §2.3 路线 A）。

- POST /api/formula-editor/batch-validate  批量公式校验（复用 G3 validate_recon_formula）
- POST /api/formula-editor/dry-run         即时公式对真实报告提取数据试算
单条实时校验前端直接调既有 POST /api/recon-rules/validate，本路由不重复实现。
"""

from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import get_current_user, require_role
from ..models.models import Report, User
from ..services.ufa.fund_extractor_bridge import ensure_fund_extractor_path
from ..services.ufa.rule_change import validate_recon_formula

ensure_fund_extractor_path()

from fund_extractor.reconciliation.evaluator import FormulaEvaluator  # noqa: E402

router = APIRouter()


class BatchValidateItem(BaseModel):
    formula: str
    rule_no: str = ""
    sheet: str = ""


class BatchValidateRequest(BaseModel):
    items: list[BatchValidateItem]


@router.post("/batch-validate")
def batch_validate(
    payload: BatchValidateRequest,
    current_user: User = Depends(get_current_user),
):
    """批量校验公式：逐条走与保存钩子同一判定（语法 invalid、语义 warnings）。"""
    results = []
    invalid_count = 0
    for idx, item in enumerate(payload.items):
        formula = _normalize_formula(item.formula)
        check = validate_recon_formula(formula, rule_no=item.rule_no, rule_sheet=item.sheet)
        if not check["valid"]:
            invalid_count += 1
        results.append({"index": idx, "rule_no": item.rule_no, **check})
    return {"total": len(results), "invalid_count": invalid_count, "results": results}


class DryRunRequest(BaseModel):
    report_id: str
    formula: str
    sheet: str = ""


def _jsonable(value):
    return float(value) if isinstance(value, Decimal) else value


def _normalize_formula(formula: str) -> str:
    """前端公式编辑器使用 `[字段]` 包裹并采用 `==` 等号，归一化为解析器支持的 `字段=字段`。"""
    normalized = formula.replace("==", "=")
    normalized = normalized.replace("[", "").replace("]", "")
    return normalized


@router.post("/dry-run")
def dry_run(
    payload: DryRunRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin", "reviewer")),
):
    """对指定报告的最新提取运行试算单条公式（不写任何结果，只读）。"""
    from ..services.ufa.account_service import latest_extract_run
    from ..services.ufa.pg_data_loader import PostgresDataLoader

    report = db.query(Report).filter(Report.id == payload.report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail={"code": "REPORT_NOT_FOUND", "message": "报告不存在"})

    extract_run = latest_extract_run(db, report.id)
    if extract_run is None:
        raise HTTPException(status_code=409, detail={"code": "NO_EXTRACT_RUN", "message": "报告尚无提取运行，无法试算"})

    store = PostgresDataLoader(db).load_store(str(extract_run.id))
    normalized_formula = _normalize_formula(payload.formula)
    result = FormulaEvaluator().evaluate_formula(normalized_formula, store)
    return {
        "report_id": str(report.id),
        "run_id": str(extract_run.id),
        "formula": payload.formula,
        "status": result.status,
        "left_value": _jsonable(result.left_value),
        "right_value": _jsonable(result.right_value),
        "diff_value": _jsonable(result.diff_value),
        "missing_fields": result.missing_fields,
        "message": result.message,
    }
