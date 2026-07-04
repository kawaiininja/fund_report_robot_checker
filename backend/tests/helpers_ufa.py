"""测试辅助工厂 —— 构造 mock UFA 对象用于导入器测试。"""
from types import SimpleNamespace


def _make_ufa_rule(
    table_name: str = "资产负债表",
    total_cols="6",
    item_col="A",
    data_start_col="B",
    item_start_row=3,
    column_names=None,
    split_col=None,
    split_keyword=None,
):
    """构造模拟 UFA ExtractRule 对象。"""
    return SimpleNamespace(
        table_name=table_name,
        total_cols=total_cols,
        item_col=item_col,
        data_start_col=data_start_col,
        item_start_row=item_start_row,
        column_names=column_names or ["期末数", "上年度"],
        split_col=split_col,
        split_keyword=split_keyword,
    )


def make_ufa_extraction_rules():
    """构造模拟 UFA ExtractionRules 对象（含年报/季报若干表）。"""
    return SimpleNamespace(rule_map={
        "年报": {
            "资产负债表": _make_ufa_rule(
                table_name="资产负债表",
                column_names=["期末数", "上年度"],
            ),
            "利润表": _make_ufa_rule(
                table_name="利润表",
                column_names=["本期", "上期"],
            ),
        },
        "季报": {
            "主要财务指标": _make_ufa_rule(
                table_name="主要财务指标",
                column_names=["本期数"],
            ),
        },
    })


def _make_ufa_recon_rule(
    formula: str = "[资产总计] == [负债合计] + [所有者权益合计]",
    rule_sheet: str = "当期勾稽",
    rule_no: str = "G-001",
    raw_formula: str = "",
    problem_type: str = "",
    severity: str = "warning",
    skip_new_fund: bool = False,
    applicable_fund_types=None,
    excluded_fund_types=None,
    applicable_fund_codes=None,
    excluded_fund_codes=None,
    remark: str = "",
):
    """构造模拟 UFA ReconciliationRule dataclass。"""
    from app.services.ufa.reconciliation.models import ReconciliationRule
    return ReconciliationRule(
        formula=formula,
        rule_sheet=rule_sheet,
        rule_no=rule_no,
        raw_formula=raw_formula or formula,
        problem_type=problem_type,
        severity=severity,
        skip_new_fund=skip_new_fund,
        applicable_fund_types=applicable_fund_types or [],
        excluded_fund_types=excluded_fund_types or [],
        applicable_fund_codes=applicable_fund_codes or [],
        excluded_fund_codes=excluded_fund_codes or [],
        remark=remark,
    )


def make_ufa_reconciliation_rules():
    """构造模拟 UFA ReconciliationRules 对象（含当期+跨期）。"""
    return SimpleNamespace(rules={
        "当期勾稽": [
            _make_ufa_recon_rule(
                formula="[资产总计] == [负债合计] + [所有者权益合计]",
                rule_no="G-001",
                problem_type="资产负债表恒等式",
            ),
            _make_ufa_recon_rule(
                formula="[营业总收入] == [营业收入] + [其他收入]",
                rule_no="G-011",
                problem_type="营业总收入构成",
            ),
        ],
        "跨期勾稽": [
            _make_ufa_recon_rule(
                formula="[期初净资产] == [上期末净资产]",
                rule_sheet="跨期勾稽",
                rule_no="G-042",
                problem_type="净资产变动表期初与上期末",
                skip_new_fund=True,
            ),
        ],
    })

