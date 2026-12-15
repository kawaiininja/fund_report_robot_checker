"""报告路由辅助函数。"""

from ..models.models import Report
from ..schemas.report import ReportOut, IssueSummary
from ..utils.filename_parser import DocumentClassifier
from .text_audit_config_service import normalize_report_type

REPORT_TYPE_MAX_LENGTH = 20

# 报告类型筛选分组：兼容主链路英文代码与种子数据中文标签。
# 放在 services 层供集成网关与 reports 路由共用（reports.py 保留同名 re-export），
# 避免 services → routers 反向依赖。
REPORT_TYPE_GROUPS: dict[str, list[str]] = {
    "quarterly": ["q1", "q2", "q3", "q4", "季报"],
    "annual": ["annual", "年报"],
    "semi": ["semi", "半年报", "中报"],
}


def parse_upload_filename(filename: str) -> dict:
    """从上传文件名推断 fund_code/report_type/period_end。"""
    classification = DocumentClassifier.classify_by_filename(filename)
    if not classification:
        return {}
    return {
        "fund_code": classification.get("fund_code"),
        "report_type": classification.get("report_type"),
        "period_end": classification.get("period_end"),
    }


def validate_upload_report_type(raw: str | None) -> str:
    """校验上传接口 report_type：受支持别名、非 global/default、且不超过库列上限 20。"""
    text = (raw or "").strip()
    if not text or len(text) > REPORT_TYPE_MAX_LENGTH:
        raise ValueError("不支持的 report_type")
    if normalize_report_type(text, strict=True) == "":
        raise ValueError("不支持的 report_type")
    return text


def make_download_url(report_id) -> str:
    """生成报告对外下载 URL，避免泄露物理路径。"""
    return f"/api/reports/{report_id}/download"


def report_to_out(r: Report, issue_counts: dict | None = None, audit_verdict: str | None = None) -> ReportOut:
    """ORM 对象 → 输出 DTO。"""
    fund_out = None
    if r.fund:
        fund_out = {
            "id": str(r.fund.id),
            "code": r.fund.code,
            "name": r.fund.name,
            "type": r.fund.type,
        }

    summary = IssueSummary(**issue_counts) if issue_counts else IssueSummary()
    download_url = make_download_url(r.id) if r.file_url else None

    return ReportOut(
        id=str(r.id),
        fund=fund_out,
        report_type=r.report_type,
        period_end=str(r.period_end),
        version=r.version,
        status=r.status,
        file_url=download_url,
        document_tree=r.parsed_structure.get("document_tree", []) if r.parsed_structure else [],
        issue_summary=summary,
        created_at=r.created_at.isoformat() if r.created_at else None,
        audit_verdict=audit_verdict,
    )
