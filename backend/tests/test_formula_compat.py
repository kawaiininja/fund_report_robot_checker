"""L1 公式兼容门禁（模块迁移方案 V2 §4.2 第 3 步 / §5.1）。

四张勾稽规则表的全量公式必须 100% 通过 FormulaParser 语法解析（语义告警不阻断，
与 G3 保存钩子同一判定标准）。测试库（SQLite）初始为空，故先从权威 xlsx
（docs/rule_engine/勾稽规则表.xlsx，即 DB 规则的导入来源）水合四张表，再从 DB
读回逐条校验——既贴合"以 DB 为唯一事实源"的门禁语义，也防止空库假通过。
"""

from pathlib import Path

import openpyxl
import pytest

from app.models.models import (
    ReconAccountingDataRule,
    ReconAuditReportRule,
    ReconCrossRule,
    ReconCurrentRule,
)
from app.services.ufa.rule_change import validate_recon_formula

REPO_ROOT = Path(__file__).resolve().parents[2]
RULES_XLSX = REPO_ROOT / "docs" / "rule_engine" / "勾稽规则表.xlsx"

SHEET_MODELS = {
    "当期勾稽": ReconCurrentRule,
    "跨期勾稽": ReconCrossRule,
    "审计报告勾稽": ReconAuditReportRule,
    "账务数据勾稽": ReconAccountingDataRule,
}
FORMULA_HEADER = "勾稽公式"
# 防回归下界：审计基线为 2002 条，规则只应增多不应大幅缩水
MIN_RULE_COUNT = 1500


def _iter_xlsx_formulas() -> list[tuple[str, str, str]]:
    """读取权威 xlsx，返回 (sheet, rule_no, formula) 三元组（跳过空公式）。"""
    wb = openpyxl.load_workbook(RULES_XLSX, read_only=True)
    rows_out: list[tuple[str, str, str]] = []
    for sheet in SHEET_MODELS:
        assert sheet in wb.sheetnames, f"权威规则表缺少 sheet: {sheet}"
        ws = wb[sheet]
        rows = ws.iter_rows(values_only=True)
        header = [str(c).strip() if c else "" for c in next(rows)]
        assert FORMULA_HEADER in header, f"{sheet} 缺少表头列: {FORMULA_HEADER}"
        col = header.index(FORMULA_HEADER)
        for idx, row in enumerate(rows, start=2):
            formula = str(row[col]).strip() if row[col] else ""
            if formula:
                rows_out.append((sheet, f"{sheet[:2]}-{idx}", formula))
    wb.close()
    return rows_out


def _hydrate_rule_tables(db) -> int:
    """把权威 xlsx 的公式灌入四张规则表，返回灌入条数。"""
    entries = _iter_xlsx_formulas()
    for sheet, rule_no, formula in entries:
        db.add(SHEET_MODELS[sheet](rule_no=rule_no[:20], formula=formula))
    db.commit()
    return len(entries)


def _read_back(db) -> list[tuple[str, str, str]]:
    """从 DB 读回全部规则公式（门禁的实际校验对象）。"""
    out: list[tuple[str, str, str]] = []
    for sheet, model in SHEET_MODELS.items():
        for row in db.query(model).all():
            out.append((sheet, row.rule_no, row.formula))
    return out


def test_rules_xlsx_present():
    """权威规则表必须存在——缺失时报错而非跳过，防止门禁静默失效。"""
    assert RULES_XLSX.is_file(), f"权威规则表不存在: {RULES_XLSX}"


def test_all_rule_formulas_parse(db):
    """门禁本体：DB 全量规则公式 100% 通过语法解析。"""
    expected = _hydrate_rule_tables(db)
    assert expected >= MIN_RULE_COUNT, (
        f"权威规则表仅 {expected} 条公式（< {MIN_RULE_COUNT}），疑似文件损坏或被误改"
    )

    stored = _read_back(db)
    assert len(stored) == expected, "水合与读回条数不一致"

    failures = []
    for sheet, rule_no, formula in stored:
        result = validate_recon_formula(formula, rule_no=rule_no, rule_sheet=sheet)
        if not result["valid"]:
            failures.append(f"[{sheet}] {rule_no}: {result['error']} | {formula[:60]}")

    assert not failures, (
        f"L1 公式门禁失败：{len(failures)}/{len(stored)} 条公式未通过解析\n"
        + "\n".join(failures[:20])
    )


# 文本列（行标签列，提取器不产出数值字段），不得作为公式字段引用的取值列。
# 回归守卫：UFA-271 右端曾误写 `_合计_行业类别`，引擎取不到右端数据项报
# field_missing；语法/语义校验均不拦截，只能靠此门禁兜底。
TEXT_VALUE_COLUMNS = ("行业类别",)


def test_no_text_column_as_value_ref():
    """任何公式字段引用不得以文本列结尾（如 `_行业类别`）。"""
    offenders = []
    for sheet, rule_no, formula in _iter_xlsx_formulas():
        for col in TEXT_VALUE_COLUMNS:
            if f"_{col}" in formula:
                offenders.append(f"[{sheet}] {rule_no}: ..._{col} | {formula[:80]}")
    assert not offenders, (
        f"{len(offenders)} 条公式引用了文本列作为取值列（引擎永远取不到该字段）\n"
        + "\n".join(offenders[:20])
    )
