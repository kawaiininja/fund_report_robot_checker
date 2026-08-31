"""报告路由辅助函数。"""

from ..models.models import Report
from ..schemas.report import ReportOut, IssueSummary
from ..utils.filename_parser import DocumentClassifier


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
