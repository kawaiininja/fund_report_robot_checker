"""清理 2025 年报审核引爆的跨期规则活雷：删除 K180/K185、K170/171/172 加货币型排除，并重跑验证。

背景（2026-08-23 /investigate 调查结论，3 条新 issue 全部为误报）：

A. K180/K185「7.4.7.18 其他费用_X_上年度 = 前年报_7.4.7.18 X_本年度」（danger 级）：
   2026-08-19 大清理（fix_007746_annual_cross_rules_and_naming.py，删
   148/149/173/174/175/176/179/181/184/186/223）漏网的同病灶活雷——
   期间标签错配。引擎 engine.py 别名「前年报 → 前年年报」（两年前的年报），
   把本报上年度（FY2024）与两年前年报本年度（FY2023）恒等比较，无会计意义；
   正确连续性形态「上年度 = 去年报_本年度」已由 K178/K183 覆盖，
   007746 2025 年报实测精确 pass（39,781.56 / 18,000 双侧一致）。
   同 Excel 规则家族模式铁证：左「上年度」配「去年报」（169 条）、
   左「前年度」配「前年报」（K34-72 等 33 条），180/185 是唯一破例的一对。
   引爆条件 = 库内首次集齐连续 3 份年报（007746 2023 年报 2026-08-22 入库），
   「前年报」首次解析到实体报告产生数值比较；此前一直 skip 未爆。
B. K172「7.4.7.16 其他收入_合计_上年度 = 去年报_…_本年度」（info 级）：
   规则形态正确，但货币基金该附注两列常年全「-」，报告不建明细表
   （040038 2024 年报 raw_text 逐字核实：7.4.7.16 仅利润表出现 1 次、全 dash）
   → 提取器零捕获 → RHS field_missing 伪报，真值 0 与 LHS「-」(=0) 实际勾稽一致。
   与 K142/144/146（货币基金无股票行）同型：结构性不适用 → 加排除基金类型
   「货币型」。K170/K171 为同表同病活雷（本次因两侧同缺 skip 未爆），一并排除。

动作：Excel 源（勾稽规则表.xlsx 跨期勾稽）删 180/185 + 170/171/172 加货币型排除
→ recon_audit_detail(跨期勾稽)/recon_cross_rule 双写 → ruleset revision bump
→ 重跑 007746/040038 2025 年报勾稽并同步问题单（3 条误报应全部消除）。

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/fix_2025_annual_cross_rule_mines_k180_k185_k172.py
"""

from __future__ import annotations

import sys
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path

ensure_fund_extractor_path()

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
from app.services.ufa.rule_change import notify_rules_changed

RECON_EXCEL = _BACKEND.parent / "docs" / "rule_engine" / "勾稽规则表.xlsx"
RULE_SHEET = "跨期勾稽"

# 期间标签错配伪规则（正确形态已由 K178/K183 覆盖且实测 pass）
DELETE_RULE_NOS = ("180", "185")
# 货币基金 7.4.7.16 常年全「-」无明细表，结构性不适用（同 K142/144/146 先例）
EXCLUDE_MONEY_MARKET = ("170", "171", "172")
MONEY_MARKET = "货币型"

GONE_RULE_CODES = tuple(f"UFA-K{no}" for no in DELETE_RULE_NOS)
EXCLUDED_RULE_CODES = tuple(f"UFA-K{no}" for no in EXCLUDE_MONEY_MARKET)

REPORTS_TO_RERUN = (
    # (report_id, 说明, 关注规则预期状态, 额外不得出现的规则)
    (
        "9e91d76e-3254-4896-9307-d971b1fc0260",
        "007746 2025年报（K180/K185 误报消除，正确形态 K178/K183 保持 pass）",
        {
            "UFA-K178": ("pass",),  # 信息披露费 上年度 39,781.56 = 去年报本年度
            "UFA-K183": ("pass",),  # 账户维护费 上年度 18,000 = 去年报本年度
        },
        (),
    ),
    (
        "37299937-ef6f-4d18-bf89-b7263a8a6982",
        "040038 2025年报（K172 field_missing 伪报消除）",
        {},
        EXCLUDED_RULE_CODES,  # 货币型排除后不得再产生结果行
    ),
)


def _fix_recon_excel() -> None:
    import openpyxl

    wb = openpyxl.load_workbook(RECON_EXCEL)
    ws = wb[RULE_SHEET]
    rows_by_no = {}
    for idx, row in enumerate(ws.iter_rows(min_row=2), start=2):
        no = str(row[0].value or "").strip()
        if no:
            rows_by_no[no] = idx

    excluded = []
    for rule_no in EXCLUDE_MONEY_MARKET:
        idx = rows_by_no.get(rule_no)
        if idx is None:
            raise RuntimeError(f"Excel 跨期勾稽缺少规则行：{rule_no}")
        cell = ws.cell(row=idx, column=7)  # 排除基金类型
        current = str(cell.value or "").strip()
        if current != MONEY_MARKET:
            cell.value = MONEY_MARKET
            excluded.append(rule_no)

    deleted = []
    for rule_no in DELETE_RULE_NOS:
        idx = rows_by_no.get(rule_no)
        if idx is not None:
            deleted.append((idx, rule_no))
    # 自底向上删行，避免行号位移；幂等：已删除则跳过
    for idx, rule_no in sorted(deleted, reverse=True):
        ws.delete_rows(idx, 1)

    if excluded or deleted:
        wb.save(RECON_EXCEL)
    print(f"Excel 跨期勾稽：加货币型排除 {excluded or '无（已是目标态）'}，"
          f"删除 {[n for _, n in deleted] or '无（已删除）'}")


def _fix_db(db) -> None:
    # --- recon_audit_detail（权威源，必须带 rule_sheet 过滤：rule_no 跨 sheet 不唯一）---
    detail_rows = (
        db.query(ReconAuditDetail)
        .filter(
            ReconAuditDetail.rule_sheet == RULE_SHEET,
            ReconAuditDetail.rule_no.in_(DELETE_RULE_NOS + EXCLUDE_MONEY_MARKET),
        )
        .all()
    )
    by_no = {r.rule_no: r for r in detail_rows}
    missing = sorted(set(EXCLUDE_MONEY_MARKET) - set(by_no))
    if missing:
        raise RuntimeError(f"recon_audit_detail({RULE_SHEET}) 缺少规则：{missing}")
    for rule_no in EXCLUDE_MONEY_MARKET:
        by_no[rule_no].excluded_fund_types = [MONEY_MARKET]
    for rule_no in DELETE_RULE_NOS:  # 幂等：已删除则跳过
        if rule_no in by_no:
            db.delete(by_no[rule_no])

    # --- recon_cross_rule（管理端/执行侧）---
    cross_rows = (
        db.query(ReconCrossRule)
        .filter(ReconCrossRule.rule_no.in_(DELETE_RULE_NOS + EXCLUDE_MONEY_MARKET))
        .all()
    )
    by_no = {r.rule_no: r for r in cross_rows}
    missing = sorted(set(EXCLUDE_MONEY_MARKET) - set(by_no))
    if missing:
        raise RuntimeError(f"recon_cross_rule 缺少规则：{missing}")
    for rule_no in EXCLUDE_MONEY_MARKET:
        by_no[rule_no].excluded_fund_types = [MONEY_MARKET]
    for rule_no in DELETE_RULE_NOS:  # 幂等：已删除则跳过
        if rule_no in by_no:
            db.delete(by_no[rule_no])

    db.flush()

    # 双写一致性校验
    for rule_no in DELETE_RULE_NOS:
        if db.query(ReconAuditDetail).filter_by(rule_sheet=RULE_SHEET, rule_no=rule_no).count():
            raise RuntimeError(f"删除后 recon_audit_detail 仍存在：{rule_no}")
        if db.query(ReconCrossRule).filter_by(rule_no=rule_no).count():
            raise RuntimeError(f"删除后 recon_cross_rule 仍存在：{rule_no}")
    for rule_no in EXCLUDE_MONEY_MARKET:
        a = db.query(ReconAuditDetail).filter_by(rule_sheet=RULE_SHEET, rule_no=rule_no).one()
        c = db.query(ReconCrossRule).filter_by(rule_no=rule_no).one()
        if a.excluded_fund_types != [MONEY_MARKET] or c.excluded_fund_types != [MONEY_MARKET]:
            raise RuntimeError(f"双写后排除基金类型不一致：{rule_no}")
    print(f"DB：删除跨期规则 {DELETE_RULE_NOS} ×2 表，"
          f"货币型排除 {EXCLUDE_MONEY_MARKET} ×2 表")


def _sync_issues(db, report, issues) -> None:
    """与生产管道一致的问题单同步（merge key 含 section，须显式映射）。"""
    issue_dicts = []
    for c in issues:
        c = c.model_copy(update={
            "issue_source": c.issue_source or "data_validator",
            "element_type": c.element_type or "data",
        })
        d = c.model_dump()
        d["section"] = getattr(c, "section_id", None) or "数据稽核"
        issue_dicts.append(d)
    persist_pipeline_issues(db, report.id, issue_dicts)


def _rerun_one(db, report_id: str, note: str, expected: dict, absent: tuple = ()) -> bool:
    report = db.query(Report).filter(Report.id == report_id).one_or_none()
    if report is None:
        raise RuntimeError(f"报告不存在：{report_id}")
    path = resolve_upload_path(report.file_url or "")
    if not path.is_file():
        raise RuntimeError(f"源文件缺失：{path}")

    from app.services.channel_u_service import run_channel_u

    disabled_codes = [
        r.code for r in db.query(Rule).filter(Rule.enabled == False).all()  # noqa: E712
    ]
    result = run_channel_u(db=db, report=report, file_path=path, disabled_rule_codes=disabled_codes)
    if result is None:
        raise RuntimeError(f"通道 U 未执行：{note}")
    _sync_issues(db, report, result.issues)
    db.commit()

    cross_run = (
        db.query(UFAReconciliationRun)
        .filter(
            UFAReconciliationRun.report_id == report.id,
            UFAReconciliationRun.scope == "cross",
        )
        .order_by(UFAReconciliationRun.created_at.desc())
        .first()
    )
    print(f"[{note}] cross run total={cross_run.rules_total} passed={cross_run.rules_passed} "
          f"failed={cross_run.rules_failed} skipped={cross_run.rules_skipped}")

    ok = True
    if expected:
        rows = (
            db.query(UFAReconciliationResult)
            .filter(
                UFAReconciliationResult.run_id == cross_run.id,
                UFAReconciliationResult.rule_code.in_(list(expected)),
            )
            .all()
        )
        statuses = {r.rule_code: r for r in rows}
        missing = sorted(set(expected) - set(statuses))
        if missing:
            print(f"  [UNEXPECTED] 规则未出现在结果中：{missing}")
            ok = False
        for code, want in expected.items():
            row = statuses.get(code)
            if row is None:
                continue
            mark = "OK" if row.status in want else "UNEXPECTED"
            if mark == "UNEXPECTED":
                ok = False
            print(f"  [{mark}] {code}: {row.status}（期望 {'/'.join(want)}，"
                  f"左={row.left_value} 右={row.right_value}）")

    # 已删除/已排除规则不得再出现
    gone_rows = (
        db.query(UFAReconciliationResult)
        .filter(
            UFAReconciliationResult.run_id == cross_run.id,
            UFAReconciliationResult.rule_code.in_(GONE_RULE_CODES + absent),
        )
        .all()
    )
    if gone_rows:
        print(f"  [UNEXPECTED] 已删除/已排除规则仍产生结果：{[r.rule_code for r in gone_rows]}")
        ok = False
    return ok


def _verify_issues() -> bool:
    db = SessionLocal()
    ok = True
    try:
        for report_id, codes in (
            ("9e91d76e-3254-4896-9307-d971b1fc0260", ("UFA-K180", "UFA-K185")),
            ("37299937-ef6f-4d18-bf89-b7263a8a6982", ("UFA-K170", "UFA-K171", "UFA-K172")),
        ):
            open_hits = []
            for code in codes:
                rows = (
                    db.query(AuditIssue)
                    .filter(
                        AuditIssue.report_id == report_id,
                        AuditIssue.title.like(f"%{code}%"),
                        AuditIssue.status == "待处理",
                    )
                    .all()
                )
                open_hits.extend(f"{code}:{r.id.hex[:8]}" for r in rows)
            if open_hits:
                ok = False
            print(f"报告 {report_id[:8]} 未消除的误报问题单：{open_hits or '无'}")
    finally:
        db.close()
    return ok


def main() -> int:
    _fix_recon_excel()

    db = SessionLocal()
    try:
        _fix_db(db)
        notify_rules_changed(db, None, "清理2025年报跨期活雷：删除K180/K185期间错配伪规则，K170/171/172加货币型排除")
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()

    # 独立脚本进程必须显式加载规则快照（否则 cross 规则集为空）
    from app.services.ufa.rules_manager import get_ufa_rules_manager

    get_ufa_rules_manager().load_at_startup()

    # --only <report_id 前缀> 可只重跑指定报告（幂等修复后增量验证用）
    only = None
    if "--only" in sys.argv:
        only = sys.argv[sys.argv.index("--only") + 1]

    ok = True
    for report_id, note, expected, absent in REPORTS_TO_RERUN:
        if only and not report_id.startswith(only):
            continue
        db = SessionLocal()
        try:
            if not _rerun_one(db, report_id, note, expected, absent):
                ok = False
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    if not _verify_issues():
        ok = False
    print("DONE" if ok else "DONE_WITH_UNEXPECTED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
