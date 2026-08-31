"""007746 年报 11 项伪 issue 修复的守卫测试（2026-08-19 调查）。

覆盖三类根因的复发防线：

1. 跨期规则期间标签错配（K148/149/173-176/179/181/184/186 已删除）：
   扫描权威 Excel 跨期勾稽 sheet，禁止两种病型公式再次出现——
   病型A「X_本年度 = 去年报/前年报_X_上年度」（本报本年流量 vs 两年前流量，
   无会计恒等意义）；病型B「X_上年度 = 去年报/前年报_X_上年度」（RHS 期间
   标签应为 本年度，正确形态即连续性校验 X_上年度 = 去年报_X_本年度）。
2. 货币基金结构性不适用（K142/144/146 股票连续性）：007746 两期年报 7.4.7.2
   源表均无股票行，规则须排除货币型基金。
3. 命名规则 AND 关键词过严（7.4.7.6 其他负债）：年报把预提费用合并为一行时
   无「预提审计费」字样 → 整表失名零提取 → 跨期 field_missing 伪报。
   关键词须与中报对齐为两项，不得含「预提审计费」。

另有 PostgresDataLoader.load_store 确定性排序守卫：同一 run 内所有行
created_at 相同，仅靠它排序时多重出现地址（活期/定期子块各有「加：应计利息」）
的 first-wins 胜者由 Postgres 物理顺序随机决定，两次重跑间翻转
（007746 K140 / 当期 108 事故）。补文档坐标决胜键后胜者恒为文档首现行。
"""

from __future__ import annotations

import re
import uuid
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pytest

openpyxl = pytest.importorskip("openpyxl")

from app.models.models import Fund, Report, UFAExtractionRun, UFAFieldValue
from app.services.ufa.pg_data_loader import PostgresDataLoader

_RULE_ENGINE_DIR = Path(__file__).resolve().parents[2] / "docs" / "rule_engine"
_RECON_EXCEL = _RULE_ENGINE_DIR / "勾稽规则表.xlsx"
_EXTRACT_EXCEL = _RULE_ENGINE_DIR / "表格提取规则表.xlsx"

# 病型A：LHS 本年度 vs RHS 去/前年报_上年度（流量期间错位两年）
_PAT_A = re.compile(r"^[^=]+本年度[^=]*=\s*(去年报|前年报)_[^=]+上年度\s*$")
# 病型B：LHS 上年度 vs RHS 去/前年报_上年度（RHS 期间标签错，应为本年度）
_PAT_B = re.compile(r"^[^=]+上年度\s*=\s*(去年报|前年报)_[^=]+上年度\s*$")

# 已删除的伪规则（病型 + 分项=合计假设的 K223），不得复活
_DELETED_RULE_NOS = {"148", "149", "173", "174", "175", "176", "179", "181", "184", "186", "223"}
_STOCK_CONTINUITY_NOS = {"142", "144", "146"}

# 当期勾稽已删除的同 sheet 重复伪规则：预提审计费（期末存量）= 审计费用（年度流量）
# 无恒等关系，且合并披露「预提费用」一行的年份行不存在 → placeholder 0 → 误报
_DELETED_CURRENT_RULE_NOS = {"122", "388"}
_ACCRUED_AUDIT_FEE_FORMULA = (
    "7.4.7.6 其他负债_预提审计费_本年度 = 7.4.7.18 其他费用_审计费用_本年度"
)


def _cross_sheet_rows():
    wb = openpyxl.load_workbook(_RECON_EXCEL, data_only=True)
    ws = wb["跨期勾稽"]
    return [
        (str(row[0] or "").strip(), str(row[1] or "").strip(), str(row[6] or "").strip())
        for row in ws.iter_rows(min_row=2, values_only=True)
        if str(row[0] or "").strip()
    ]


def test_no_misaligned_period_tag_rules_in_cross_sheet():
    """跨期勾稽不得再出现期间标签错配公式（病型A/B）。"""
    offenders = [
        (no, formula)
        for no, formula, _ in _cross_sheet_rows()
        if formula and (_PAT_A.search(formula) or _PAT_B.search(formula))
    ]
    assert not offenders, f"跨期勾稽存在期间标签错配规则: {offenders}"


def test_deleted_bogus_rules_do_not_resurface():
    rows = _cross_sheet_rows()
    resurrected = sorted({no for no, _, _ in rows} & _DELETED_RULE_NOS)
    assert not resurrected, f"已删除的伪规则复活: {resurrected}"


def test_stock_continuity_rules_exclude_money_market():
    """股票连续性规则（货币型基金无股票行）须排除货币型。"""
    rows = {no: excluded for no, _, excluded in _cross_sheet_rows()}
    for no in sorted(_STOCK_CONTINUITY_NOS):
        assert no in rows, f"跨期勾稽缺少规则 {no}"
        assert "货币型" in rows[no], f"规则 {no} 未排除货币型基金: {rows[no]!r}"


def test_deleted_current_scope_pseudo_rules_do_not_resurface():
    """当期勾稽 122/388（预提审计费存量=审计费用流量，同式重复）不得复活。"""
    wb = openpyxl.load_workbook(_RECON_EXCEL, data_only=True)
    ws = wb["当期勾稽"]
    rows = [
        (str(row[0] or "").strip(), str(row[1] or "").strip())
        for row in ws.iter_rows(min_row=2, values_only=True)
        if str(row[0] or "").strip()
    ]
    resurrected = sorted({no for no, _ in rows} & _DELETED_CURRENT_RULE_NOS)
    assert not resurrected, f"已删除的当期伪规则复活: {resurrected}"
    formula_hits = [no for no, f in rows if f == _ACCRUED_AUDIT_FEE_FORMULA]
    assert not formula_hits, f"伪命题公式换号复活: {formula_hits}"


def test_other_liability_naming_keywords_not_overstrict():
    """7.4.7.6 其他负债命名关键词不得要求「预提审计费」（合并披露一行时失名）。"""
    wb = openpyxl.load_workbook(_EXTRACT_EXCEL, data_only=True)
    ws = wb["表格命名规则（关键词）"]
    hits = []
    for row in ws.iter_rows(min_row=2, values_only=True):
        names = [str(c or "") for c in row[2:8]]
        if any("7.4.7.6 其他负债" in n for n in names):
            hits.append((str(row[0] or ""), str(row[1] or "")))
    assert hits, "命名规则表缺少 7.4.7.6 其他负债条目"
    for report_type, keywords in hits:
        assert "预提审计费" not in keywords, (
            f"{report_type} 的 7.4.7.6 命名关键词过严: {keywords!r} "
            "（年报预提费用合并披露时整表失名）"
        )
        assert "应付券商交易单元保证金" in keywords and "应付赎回费" in keywords


# ---- PostgresDataLoader.load_store 确定性排序 ----


def _make_run(db, fund_code: str = "007746") -> UFAExtractionRun:
    fund = Fund(code=fund_code, name="测试货币基金", type="货币型")
    db.add(fund)
    db.flush()
    report = Report(
        fund_id=fund.id,
        report_type="annual",
        period_end=date(2023, 12,31),
        status="待审核",
    )
    db.add(report)
    db.flush()
    run = UFAExtractionRun(
        report_id=report.id,
        fund_code=fund_code,
        report_type="年报",
        period="2023",
        source_file="",
        status="success",
    )
    db.add(run)
    db.flush()
    return run


def test_load_store_duplicate_address_winner_is_first_in_document(db):
    """同一地址多行且 created_at 全相同时，first-wins 胜者必须是文档首现行。

    事故还原：007746 货币资金附注的活期/定期子块各有「加：应计利息」行
    （60.31 活期 vs 70,200 定期），逆序插入模拟 Postgres 物理序不确定；
    修复前胜者随机 → K140/当期 108 在两次重跑间翻转。
    """
    run = _make_run(db)
    ts = datetime(2026, 8, 19, 14, 25, 37, tzinfo=timezone.utc)
    addr = "7.4.7.1 货币资金_加：应计利息_本年度"
    # 逆文档序插入：定期块（row=7, 70200）先插，活期块（row=3, 60.31）后插
    for value, src_row in ((Decimal("70200.00"), 7), (Decimal("60.31"), 3)):
        db.add(UFAFieldValue(
            run_id=run.id,
            report_id=run.report_id,
            category="7.4.7.1 货币资金",
            ufa_address=addr,
            label="加：应计利息",
            raw_value=f"{value:,.2f}",
            numeric_value=value,
            source_table_index=14,
            source_row=src_row,
            source_col=1,
            created_at=ts,
        ))
    db.flush()

    store = PostgresDataLoader(db).load_store(str(run.id))
    assert store.get(addr) == Decimal("60.31"), (
        "多重出现地址的胜者必须是文档首现行（活期子块 60.31）"
    )


def test_load_store_tolerates_null_source_coords(db):
    """无文档坐标的字段（段落提取）不参与坐标排序且不应崩溃。"""
    run = _make_run(db)
    db.add(UFAFieldValue(
        run_id=run.id,
        report_id=run.report_id,
        category="段落",
        ufa_address="2.1 基金基本情况_基金名称_本期",
        label="基金名称",
        raw_value="华安现金润利",
        numeric_value=None,
        source_table_index=None,
        source_row=None,
        source_col=None,
    ))
    db.flush()
    store = PostgresDataLoader(db).load_store(str(run.id))
    assert store.has_field("2.1 基金基本情况_基金名称_本期")
