import argparse
import asyncio
import json
import sys
import time
import uuid
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from docx import Document
from app.core.config import settings
from app.core.database import SessionLocal
from app.core.file_safety import register_allowed_dir
from app.models.models import AuditIssue, AuditSession, Fund, Report, User
from app.services.audit_pipeline import run_audit_pipeline
from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path
from app.services.ufa.rules_manager import get_ufa_rules_manager


def build_fifty_page_docx(path: Path) -> None:
    document = Document()
    for page in range(50):
        document.add_heading(f"第 {page + 1} 节 管理人报告", level=1)
        text = (
            "本基金保证稳健收益，过往业绩不预示未来表现。"
            if page == 0
            else "本基金力争稳健收益，过往业绩不预示未来表现。"
        )
        document.add_paragraph(text * 12)
        table = document.add_table(rows=2, cols=2)
        table.rows[0].cells[0].text = "项目"
        table.rows[0].cells[1].text = "本期金额"
        table.rows[1].cells[0].text = "基金资产净值"
        table.rows[1].cells[1].text = "1000000.00"
        if page < 49:
            document.add_page_break()
    document.save(path)


async def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--docx", type=Path, required=True)
    parser.add_argument("--fund-code", required=False, default=None)
    parser.add_argument("--generate", action="store_true")
    args = parser.parse_args()
    if not settings.SERVER_ZERO_LLM_MODE or settings.LLM_API_KEY or settings.LLM_CHAT_API_KEY:
        raise RuntimeError("必须先设置 SERVER_ZERO_LLM_MODE=true 并清空两个 LLM Key")

    ensure_fund_extractor_path()
    ufa_manager = get_ufa_rules_manager()
    ufa_manager.load_at_startup(fail_fast=False)
    ufa_status = ufa_manager.status()

    docx = args.docx.resolve()
    docx.parent.mkdir(parents=True, exist_ok=True)
    if args.generate:
        build_fifty_page_docx(docx)
    if not docx.is_file():
        raise FileNotFoundError(docx)
    register_allowed_dir(docx.parent)

    db = SessionLocal()
    try:
        fund = (
            db.query(Fund).filter(Fund.code == args.fund_code).one()
            if args.fund_code
            else db.query(Fund).order_by(Fund.code.asc()).first()
        )
        if fund is None:
            raise RuntimeError("本地测试库缺少 Fund 记录")
        operator = db.query(User).filter(User.role == "admin", User.is_active.is_(True)).first()
        if operator is None:
            raise RuntimeError("本地测试库缺少启用的 admin 用户")
        report = Report(
            id=uuid.uuid4(), fund_id=fund.id, report_type="年报",
            period_end=date(2026, 12, 31), status="审核中", file_url=str(docx),
        )
        session = AuditSession(
            id=uuid.uuid4(), report_id=report.id, operator=operator.id,
        )
        db.add_all([report, session])
        db.commit()
        started = time.perf_counter()
        await run_audit_pipeline(
            task_id=str(session.id), report_id=str(report.id),
            session_id=str(session.id), audit_only=False,
        )
        elapsed = time.perf_counter() - started
        db.refresh(report)
        issues_found = db.query(AuditIssue).filter(AuditIssue.report_id == report.id).count()
        result = {
            "report_id": str(report.id), "seconds": round(elapsed, 3),
            "status": report.status, "issues_found": issues_found,
            "sections": len((report.parsed_structure or {}).get("sections", [])),
            "rules_loaded": ufa_status.get("loaded", False),
            "warnings": ufa_status.get("warnings", []),
            "reconciliation_current": ufa_status.get("reconciliation_current", 0),
            "reconciliation_cross": ufa_status.get("reconciliation_cross", 0),
            "llm_mode": "zero_llm",
        }
        print(json.dumps(result, ensure_ascii=False))
        return 0 if (
            report.status == "待复核"
            and result["sections"] > 0
            and result["rules_loaded"]
            and not result["warnings"]
            and elapsed < 30
        ) else 1
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
