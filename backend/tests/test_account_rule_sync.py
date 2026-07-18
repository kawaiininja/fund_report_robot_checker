"""账务规则变更同步勾稽公式测试。"""
from app.models.models import ReconAccountingDataRule
from app.services.ufa.account_rule_sync import sync_accounting_formulas


def _rule(formula):
    return ReconAccountingDataRule(rule_no="ZW001", formula=formula)


def test_sync_table_name_change(db):
    db.add(_rule("账务_资产负债表_资产总计_期末数 = 年报_资产总计"))
    db.add(_rule("账务_利润表_净利润_本期 > 0"))
    db.commit()
    count = sync_accounting_formulas(
        db,
        {"table_name": "资产负债表", "col_names": ["期末数"]},
        {"table_name": "资产负债表新", "col_names": ["期末数"]},
    )
    assert count == 1
    formulas = {r.formula for r in db.query(ReconAccountingDataRule).all()}
    assert "账务_资产负债表新_资产总计_期末数 = 年报_资产总计" in formulas
    assert "账务_利润表_净利润_本期 > 0" in formulas


def test_sync_col_name_change(db):
    db.add(_rule("账务_资产负债表_资产总计_期末数 = 1"))
    db.commit()
    count = sync_accounting_formulas(
        db,
        {"table_name": "资产负债表", "col_names": ["期末数", "期初数"]},
        {"table_name": "资产负债表", "col_names": ["年末数", "期初数"]},
    )
    assert count == 1
    assert db.query(ReconAccountingDataRule).one().formula == "账务_资产负债表_资产总计_年末数 = 1"


def test_sync_no_change(db):
    db.add(_rule("账务_资产负债表_资产总计_期末数 = 1"))
    db.commit()
    count = sync_accounting_formulas(
        db,
        {"table_name": "资产负债表", "col_names": ["期末数"]},
        {"table_name": "资产负债表", "col_names": ["期末数"]},
    )
    assert count == 0


def test_sync_empty_new_value_no_mapping(db):
    # 新值为空不产生映射（对齐源：old 与 new 均非空才建映射）
    db.add(_rule("账务_资产负债表_资产总计_期末数 = 1"))
    db.commit()
    count = sync_accounting_formulas(
        db,
        {"table_name": "资产负债表", "col_names": ["期末数"]},
        {"table_name": "", "col_names": []},
    )
    assert count == 0
