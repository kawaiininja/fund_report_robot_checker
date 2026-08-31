"""重跑 040038（华安日日鑫）2024 四季报的通道 U（提取 + 当期/跨期勾稽 + 问题单同步）。

背景：跨期规则 628/629（份额三年报窗口复利连续性勾稽，2026-08-18 新增）补齐了
三份额基金（040038 H 类）年报/四季报窗口的覆盖缺口；G-四季报-628/629 变体因
canonical 映射未覆盖份额三而手工双写。本脚本走生产同款通道 U 闭环
（run_channel_u）重跑 Q4 报告，验证：
- UFA-KG-四季报-628（份额三净值收益率版）预期 pass（≈0.0162）
- UFA-KG-四季报-629（份额三基准收益率版）预期 failed（≈0.0308 vs 0.013537，
  与 623/625 同根因真异常——2024Q3 基准累计列口径断裂在年报窗口的回声）
- 原有 622/624 pass、623/625 failed 保持不变

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/rerun_040038_q4_2024_cross_share3.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.core.database import SessionLocal
from app.core.file_safety import safe_resolve_upload_path as resolve_upload_path
from app.models.models import (
    AuditIssue,
    ReconAuditDetail,
    ReconCrossRule,
    Report,
    Rule,
    UFAReconciliationResult,
    UFAReconciliationRun,
)
from app.services.result_aggregator import persist_pipeline_issues

DEFAULT_REPORT_ID = "f7640963-4c43-49e3-a225-8a70712fcbba"
EXPECTED_FUND_CODE = "040038"
EXPECTED_REPORT_TYPE = "q4"
NEW_RULE_NUMBERS = ("628", "629", "G-四季报-628", "G-四季报-629")
WATCH_RULE_CODES = tuple(f"UFA-KG-四季报-{n}" for n in ("622", "623", "624", "625", "628", "629"))
EXPECTED = {
    "UFA-KG-四季报-622": "pass",
    "UFA-KG-四季报-623": "failed",
    "UFA-KG-四季报-624": "pass",
    "UFA-KG-四季报-625": "failed",
    "UFA-KG-四季报-628": "pass",
    "UFA-KG-四季报-629": "failed",
}


def _assert_rules_present(db) -> None:
    for model, table_name in ((ReconCrossRule, "recon_cross_rule"), (ReconAuditDetail, "recon_audit_detail")):
        rows = db.query(model).filter(model.rule_no.in_(NEW_RULE_NUMBERS)).all()
        found = {r.rule_no for r in rows}
        missing = sorted(set(NEW_RULE_NUMBERS) - found)
        if missing:
            raise RuntimeError(f"{table_name} 缺少新规则：{missing}")


def main() -> int:
    db = SessionLocal()
    try:
        report = db.query(Report).filter(Report.id == DEFAULT_REPORT_ID).one_or_none()
        if report is None:
            raise RuntimeError(f"报告不存在：{DEFAULT_REPORT_ID}")
        if (
            report.fund is None
            or report.fund.code != EXPECTED_FUND_CODE
            or report.report_type != EXPECTED_REPORT_TYPE
        ):
            raise RuntimeError(
                "目标报告不符合预期："
                f"fund={getattr(report.fund, 'code', None)}, "
                f"report_type={report.report_type}"
            )

        _assert_rules_present(db)

        path = resolve_upload_path(report.file_url or "")
        if not path.is_file():
            raise RuntimeError(f"源文件缺失：{path}")

        from app.services.channel_u_service import run_channel_u
        from app.services.ufa.rules_manager import get_ufa_rules_manager

        # 独立脚本进程必须显式加载规则快照（服务进程在应用启动时已加载；
        # 未加载时 get_reconciliation_rules 只返回内置规则，cross 为空）
        get_ufa_rules_manager().load_at_startup()

        disabled_codes = [
            r.code for r in db.query(Rule).filter(Rule.enabled == False).all()  # noqa: E712
        ]
        result = run_channel_u(
            db=db, report=report, file_path=path, disabled_rule_codes=disabled_codes
        )
        if result is None:
            raise RuntimeError("通道 U 未执行（非 DOCX？）")

        issues = [
            c.model_copy(update={
                "issue_source": c.issue_source or "data_validator",
                "element_type": c.element_type or "data",
            })
            for c in result.issues
        ]
        # persist_pipeline_issues 的 merge key 含 section：生产管道由 audit_pipeline
        # 显式写入 section=candidate.section_id（通道 U 为「数据稽核」）。model_dump
        # 的字段名是 section_id 而非 section，须显式映射，否则 section=None 导致
        # merge key 错位——旧单被误置「已消除」并插入重复行。
        issue_dicts = []
        for c in issues:
            d = c.model_dump()
            d["section"] = getattr(c, "section_id", None) or "数据稽核"
            issue_dicts.append(d)
        persist_pipeline_issues(db, report.id, issue_dicts)
        db.commit()

        # 取重跑后的最新 cross 运行结果
        cross_run = (
            db.query(UFAReconciliationRun)
            .filter(
                UFAReconciliationRun.report_id == report.id,
                UFAReconciliationRun.scope == "cross",
            )
            .order_by(UFAReconciliationRun.created_at.desc())
            .first()
        )
        rows = (
            db.query(UFAReconciliationResult)
            .filter(
                UFAReconciliationResult.run_id == cross_run.id,
                UFAReconciliationResult.rule_code.in_(WATCH_RULE_CODES),
            )
            .all()
        )
        statuses = {r.rule_code: r for r in rows}
        missing = sorted(set(WATCH_RULE_CODES) - set(statuses))
        if missing:
            raise RuntimeError(f"重跑后规则未出现在结果中：{missing}")

        ok = True
        print(f"跨期勾稽重跑完成（run {str(cross_run.id)[:8]}，total={cross_run.rules_total}, "
              f"passed={cross_run.rules_passed}, failed={cross_run.rules_failed}, "
              f"skipped={cross_run.rules_skipped}）")
        for code in WATCH_RULE_CODES:
            row = statuses[code]
            mark = "OK" if row.status == EXPECTED[code] else "UNEXPECTED"
            if mark == "UNEXPECTED":
                ok = False
            print(f"  [{mark}] {code}: {row.status}"
                  f"（左={row.left_value} 右={row.right_value} 差={row.diff_value}）")

        new_issues = (
            db.query(AuditIssue)
            .filter(
                AuditIssue.report_id == report.id,
                AuditIssue.title.like("%四季报-628%"),
            )
            .all()
            + db.query(AuditIssue)
            .filter(
                AuditIssue.report_id == report.id,
                AuditIssue.title.like("%四季报-629%"),
            )
            .all()
        )
        print(f"问题中心 628/629 问题单：{len(new_issues)} 条")
        for issue in new_issues:
            print(f"  issue {issue.id.hex[:8]} [{issue.severity}] {issue.title}")

        return 0 if ok else 1
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


if __name__ == "__main__":
    raise SystemExit(main())
