"""修复 007746（华安现金润利）2024 年报 11 项伪 issue 的三类根因，并重跑验证。

背景（2026-08-19 /investigate 调查结论，11 项 issue 全部为误报）：

A. 跨期规则期间标签错配（权威 Excel 编写错误，danger 级）：
   - K173/K175「X_本年度 = 去年报_X_上年度」把本报 2024 年费用流量与去年报
     2022 年费用流量做恒等比较，无会计意义；正确的连续性形态
     「X_上年度 = 去年报_X_本年度」已由 K178/K183 覆盖且实测精确 pass；
   - K184「X_上年度 = 去年报_X_上年度」比较 2023 vs 2022，与 K183 重复且错；
   - 同病灶活雷：K149/K174/K176（本年度 vs 前年报_上年度）、K179/K181/K186
     （上年度 vs 去/前年报_上年度），本次因前年报缺失 skip 或数值巧合 pass
     而未爆，一并清理；
   - K175/K184 同样误伤 040038 2024 年报。
B. 分项=合计恒真假设（danger 级）：K223 把附注分项「货币资金_活期存款_上年度」
   与中报资产负债表「货币资金_上年度」（合计）恒等，007746 差值恰为定期存款
   10,070,200；正确口径已由 K222（7.1 资产负债表）/K224（附注合计）覆盖且
   双双 pass。同样误伤 040038 2024 年报。
C. field_missing 两类（info 级）：
   - K142/144/146（7.4.7.2 股票 成本/公允价值/公允价值变动 连续性）：货币基金
     两期年报 7.4.7.2 源表均无股票行（已核对原文），规则结构性不适用 →
     加排除基金类型「货币型」；
   - K150/151/152/154（7.4.7.6 其他负债连续性）：2023 年报该表真实存在且数值
     全部勾稽一致（合计 152,888.14、应付交易费用 3,888.14），但命名规则
     AND 关键词 [应付券商交易单元保证金 & 应付赎回费 & 预提审计费] 过严——
     该年报预提费用合并为一行、无「预提审计费」字样 → 整表失名零提取 →
     RHS 缺失误报。关键词与中报规则对齐为两项。
D. 当期勾稽 122/388（2026-08-19 二轮）：同 sheet 完全重复的两条
   「7.4.7.6 其他负债_预提审计费_本年度 = 7.4.7.18 其他费用_审计费用_本年度」。
   期末预提存量与年度费用流量本无恒等关系（既往学习 formula-alias-reorder
   已记为伪命题），且遇合并披露「预提费用」一行的年份（007746 2023 年报）
   行不存在 → 落 placeholder 0 → failed 误报，一单双开。两条一并删除。
   （审计报告勾稽 87/93 为审计报告↔年报一致性校验，与本报表内存量流量
   恒等不同义，不动。）

动作：Excel 源双改（勾稽规则表.xlsx 跨期勾稽 + 表格提取规则表.xlsx 命名规则）
→ recon_audit_detail(跨期勾稽)/recon_cross_rule/ext_naming_rule 三表双写 →
ruleset revision bump → 重跑 007746 2023 年报（让提取修复生效）→
重跑 007746/040038 2024 年报勾稽并同步问题单。

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/fix_007746_annual_cross_rules_and_naming.py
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
    ExtNamingRule,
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
EXTRACT_EXCEL = _BACKEND.parent / "docs" / "rule_engine" / "表格提取规则表.xlsx"
RULE_SHEET = "跨期勾稽"

# 期间标签错配/分项=合计，均为伪规则（正确形态已被其他规则覆盖）
# 148 为 173 的同病孪生（本年度 = 去年报_上年度），007746 上因去年报 RHS 缺失
# 走 skipped 未爆，属活雷，一并删除
DELETE_RULE_NOS = ("148", "149", "173", "174", "175", "176", "179", "181", "184", "186", "223")
# 货币基金无股票持仓行，结构性不适用
EXCLUDE_MONEY_MARKET = ("142", "144", "146")
MONEY_MARKET = "货币型"

OLD_NAMING_KEYWORDS = "应付券商交易单元保证金&应付赎回费&预提审计费"
NEW_NAMING_KEYWORDS = "应付券商交易单元保证金&应付赎回费"
NAMING_TABLE = "7.4.7.6 其他负债"

GONE_RULE_CODES = tuple(f"UFA-K{no}" for no in DELETE_RULE_NOS)
EXCLUDED_RULE_CODES = tuple(f"UFA-K{no}" for no in EXCLUDE_MONEY_MARKET)

# 当期勾稽：122/388 完全重复的伪命题规则（预提审计费存量 = 审计费用流量）
CURRENT_SHEET = "当期勾稽"
DELETE_CURRENT_RULE_NOS = ("122", "388")
GONE_CURRENT_RULE_CODES = tuple(f"UFA-{no}" for no in DELETE_CURRENT_RULE_NOS)
FIXED_ISSUE_CODES_007746 = GONE_RULE_CODES + EXCLUDED_RULE_CODES + (
    "UFA-K150", "UFA-K151", "UFA-K152", "UFA-K154",
)

REPORTS_TO_RERUN = (
    # (report_id, 说明, 关注规则预期状态(可多个), 额外不得出现的规则)
    ("23d167a4-b795-4b86-81f7-e202635504cd", "007746 2023年报（重提取，7.4.7.6 应出现）", {}, ()),
    (
        "6201be6d-1f52-4361-b324-c3c0b1448dd4",
        "007746 2024年报（11 项误报应全部消除）",
        {
            # 连续性正确形态保持 pass
            "UFA-K140": ("pass",),  # 多重出现地址确定性首现（文档序）后恢复 pass
            "UFA-K141": ("pass",), "UFA-K143": ("pass",), "UFA-K145": ("pass",),
            "UFA-K147": ("pass",), "UFA-K177": ("pass",), "UFA-K178": ("pass",),
            "UFA-K182": ("pass",), "UFA-K183": ("pass",), "UFA-K187": ("pass",),
            "UFA-K222": ("pass",), "UFA-K224": ("pass",),
            # 2023 年报提取补齐后：有值的对子精确 pass；两侧均为「-」的对子
            # 视引擎空值处理为 pass 或 skipped 均可接受
            "UFA-K151": ("pass",), "UFA-K154": ("pass",),
            "UFA-K150": ("pass", "skipped"), "UFA-K152": ("pass", "skipped"),
        },
        EXCLUDED_RULE_CODES,  # 货币型排除后不得再产生结果行
    ),
    (
        "afafff44-75e5-4f8a-acac-f84c1f9b46ba",
        "040038 2024年报（K175/K184/K223 误报消除，真异常保留）",
        {
            # 现存 8 条 failed 中其余 5 条不受本修复影响，必须保持 failed
            # （K497/K499 为 3.1 提取侧缺值回声；K623/K625/K629 为份额基准
            # 复利断裂真异常，切勿误伤）
            "UFA-K497": ("failed",), "UFA-K499": ("failed",),
            "UFA-K623": ("failed",), "UFA-K625": ("failed",), "UFA-K629": ("failed",),
        },
        (),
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

    # 当期勾稽 sheet：删除 122/388（同 sheet 重复伪规则）
    ws_cur = wb[CURRENT_SHEET]
    cur_deleted = []
    cur_rows = {}
    for idx, row in enumerate(ws_cur.iter_rows(min_row=2), start=2):
        no = str(row[0].value or "").strip()
        if no:
            cur_rows[no] = idx
    for rule_no in DELETE_CURRENT_RULE_NOS:
        idx = cur_rows.get(rule_no)
        if idx is not None:
            cur_deleted.append((idx, rule_no))
    for idx, rule_no in sorted(cur_deleted, reverse=True):
        ws_cur.delete_rows(idx, 1)

    if excluded or deleted or cur_deleted:
        wb.save(RECON_EXCEL)
    print(f"Excel 跨期勾稽：加货币型排除 {excluded or '无（已是目标态）'}，"
          f"删除 {[n for _, n in deleted] or '无（已删除）'}；"
          f"当期勾稽删除 {[n for _, n in cur_deleted] or '无（已删除）'}")


def _fix_naming_excel() -> None:
    import openpyxl

    wb = openpyxl.load_workbook(EXTRACT_EXCEL)
    ws = wb["表格命名规则（关键词）"]
    updated = []
    for idx, row in enumerate(ws.iter_rows(min_row=2), start=2):
        keywords = str(row[1].value or "").strip()
        names = [str(c.value or "").strip() for c in row[2:8]]
        if keywords == OLD_NAMING_KEYWORDS and NAMING_TABLE in names:
            ws.cell(row=idx, column=2).value = NEW_NAMING_KEYWORDS
            updated.append((idx, str(row[0].value)))
    if updated:
        wb.save(EXTRACT_EXCEL)
    print(f"Excel 表格命名规则：更新行 {updated or '无（已是目标态）'}")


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

    # --- 当期勾稽：删除重复的 122/388（recon_audit_detail 当期 sheet + recon_current_rule）---
    from app.models.models import ReconCurrentRule

    cur_detail_deleted = 0
    for r in db.query(ReconAuditDetail).filter(
        ReconAuditDetail.rule_sheet == CURRENT_SHEET,
        ReconAuditDetail.rule_no.in_(DELETE_CURRENT_RULE_NOS),
    ).all():
        db.delete(r)
        cur_detail_deleted += 1
    cur_rule_deleted = 0
    for r in db.query(ReconCurrentRule).filter(
        ReconCurrentRule.rule_no.in_(DELETE_CURRENT_RULE_NOS),
    ).all():
        db.delete(r)
        cur_rule_deleted += 1

    # --- ext_naming_rule：7.4.7.6 其他负债（年报/审计报告）关键词放宽 ---
    naming_updated = 0
    for row in db.query(ExtNamingRule).all():
        names = row.table_names if isinstance(row.table_names, list) else []
        keywords = row.keywords if isinstance(row.keywords, list) else []
        if NAMING_TABLE in names and "预提审计费" in keywords:
            row.keywords = [k for k in keywords if k != "预提审计费"]
            naming_updated += 1
    if naming_updated not in (0, 2):  # 0 = 已是目标态（幂等重跑）
        raise RuntimeError(f"ext_naming_rule 预期更新 2 行（年报/审计报告），实际 {naming_updated}")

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
    for rule_no in DELETE_CURRENT_RULE_NOS:
        if db.query(ReconAuditDetail).filter_by(rule_sheet=CURRENT_SHEET, rule_no=rule_no).count():
            raise RuntimeError(f"删除后 recon_audit_detail({CURRENT_SHEET}) 仍存在：{rule_no}")
        if db.query(ReconCurrentRule).filter_by(rule_no=rule_no).count():
            raise RuntimeError(f"删除后 recon_current_rule 仍存在：{rule_no}")
    print(f"DB：删除跨期规则 {len(DELETE_RULE_NOS)} 条 ×2 表，"
          f"删除当期规则 {DELETE_CURRENT_RULE_NOS} ×2 表，"
          f"货币型排除 {len(EXCLUDE_MONEY_MARKET)} 条 ×2 表，命名规则更新 {naming_updated} 行")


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
        print(f"  [UNEXPECTED] 已删除规则仍产生结果：{[r.rule_code for r in gone_rows]}")
        ok = False
    return ok


def _verify_issues() -> None:
    db = SessionLocal()
    try:
        for report_id, codes in (
            ("6201be6d-1f52-4361-b324-c3c0b1448dd4", FIXED_ISSUE_CODES_007746),
            ("afafff44-75e5-4f8a-acac-f84c1f9b46ba", ("UFA-K175", "UFA-K184", "UFA-K223")),
            ("23d167a4-b795-4b86-81f7-e202635504cd", ("UFA-122", "UFA-388", "UFA-108")),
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
            print(f"报告 {report_id[:8]} 未消除的误报问题单：{open_hits or '无'}")
    finally:
        db.close()


def _verify_2023_current_run() -> bool:
    """007746 2023年报最新 current 勾稽：122/388 已删不得出现，failed 应归零。"""
    db = SessionLocal()
    try:
        run = (
            db.query(UFAReconciliationRun)
            .filter(
                UFAReconciliationRun.report_id == "23d167a4-b795-4b86-81f7-e202635504cd",
                UFAReconciliationRun.scope == "current",
            )
            .order_by(UFAReconciliationRun.created_at.desc())
            .first()
        )
        if run is None:
            print("2023年报无 current 勾稽运行")
            return False
        rows = db.query(UFAReconciliationResult).filter(
            UFAReconciliationResult.run_id == run.id,
            UFAReconciliationResult.rule_code.in_(GONE_CURRENT_RULE_CODES),
        ).all()
        ok = not rows and (run.rules_failed or 0) == 0
        print(f"2023年报 current run：failed={run.rules_failed}，"
              f"122/388 残留结果={[r.rule_code for r in rows] or '无'}"
              f"（{'OK' if ok else 'UNEXPECTED'}）")
        return ok
    finally:
        db.close()


def main() -> int:
    _fix_recon_excel()
    _fix_naming_excel()

    db = SessionLocal()
    try:
        _fix_db(db)
        notify_rules_changed(db, None, "清理007746年报伪跨期规则+货币基金排除+7.4.7.6命名关键词放宽")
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

    _verify_issues()
    if not _verify_2023_current_run():
        ok = False
    print("DONE" if ok else "DONE_WITH_UNEXPECTED")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
