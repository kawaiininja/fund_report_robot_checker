from fund_extraction.extractors.fund_expenses import extract_fund_expenses

from .conftest import MockReader


def test_fund_expenses_annual(meta_annual):
    tables = [
        {
            "index": 0,
            "headers": ["项目", "本期（2025年1月1日至12月31日）", "上年度可比期间"],
            "rows": [
                ["当期发生的基金应支付的管理费", "36,425,022.28", "39,463,669.91"],
            ],
        },
        {
            "index": 1,
            "headers": ["项目", "本期（2025年1月1日至12月31日）", "上年度可比期间"],
            "rows": [
                ["当期发生的基金应支付的托管费", "6,070,837.03", "6,577,278.30"],
            ],
        },
    ]
    reader = MockReader(tables)
    rows = extract_fund_expenses(reader, meta_annual)
    assert len(rows) == 2
    types = {r.expense_type for r in rows}
    assert types == {"管理费", "托管费"}
    mgmt = next(r for r in rows if r.expense_type == "管理费")
    assert mgmt.amount == "36,425,022.28"
    assert mgmt.amount_prev == "39,463,669.91"


def test_fund_expenses_skip_quarterly(meta_q1):
    tables = [
        {
            "index": 0,
            "headers": ["项目", "本期", "上年度"],
            "rows": [["当期发生的基金应支付的管理费", "1.00", "2.00"]],
        }
    ]
    reader = MockReader(tables)
    assert extract_fund_expenses(reader, meta_q1) == []
