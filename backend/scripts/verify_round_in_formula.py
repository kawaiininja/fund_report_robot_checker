"""验证 ROUND 在公式里被实际执行。

构造一个精度高于 4 位小数的 mock 本期字段，对比加/不加 ROUND 时 left_value 的差异。
若 ROUND 生效，两个公式的 left_value 应该不同；若 ROUND 是 dead code，两者应一致。

用法：
    cd backend && /opt/anaconda3/bin/python3.12 scripts/verify_round_in_formula.py
"""
import sys
from decimal import Decimal
from pathlib import Path

_BACKEND = Path(__file__).resolve().parent.parent
if str(_BACKEND) not in sys.path:
    sys.path.insert(0, str(_BACKEND))

from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path
ensure_fund_extractor_path()

from fund_extractor.reconciliation.formula_parser import FormulaParser
from fund_extractor.reconciliation.evaluator import FormulaEvaluator
from fund_extractor.ufa.store import UFAStore
from fund_extractor.ufa.address import ExtractedField


def add(store, ufa, raw, num):
    store.add(ExtractedField(
        table_name="", share="", sub_table="", item="", period="",
        column_name="", raw_value=raw, numeric_value=Decimal(num), ufa=ufa,
        source_table_index=None, source_row=None, source_col=None,
    ))


def main():
    current_field = "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_自基金合同生效起至今_份额净值增长率"
    last_year_field = "去年报_3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_自基金合同生效起至今_份额净值增长率"
    target_field = "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_过去六个月_份额净值增长率"

    store = UFAStore()
    # 本期字段：高精度 1.432012345（远超 4 位小数）
    add(store, current_field, "143.2012345%", "1.432012345")
    add(store, last_year_field, "160%", "1.6")
    add(store, target_field, "-10.46%", "-0.1046")

    evaluator = FormulaEvaluator()

    f_no_round = f"(1 + {current_field}) / (1 + {last_year_field}) - 1 = {target_field}"
    f_with_round = f"(1 + ROUND({current_field}, 4)) / (1 + {last_year_field}) - 1 = {target_field}"

    eq_a = FormulaParser().parse(f_no_round)
    eq_b = FormulaParser().parse(f_with_round)
    result_a = evaluator.evaluate_equation(eq_a, store)
    result_b = evaluator.evaluate_equation(eq_b, store)

    print("=" * 70)
    print("ROUND 实际执行验证（高精度 mock 字段）")
    print("=" * 70)
    print(f"本期字段原始值:    1.432012345  (高精度，超过 4 位小数)")
    print(f"ROUND(本期, 4):    1.4320")
    print()
    print(f"公式 A (无 ROUND): left = {result_a.left_value}")
    print(f"公式 B (含 ROUND): left = {result_b.left_value}")
    print()
    diff = result_a.left_value - result_b.left_value
    print(f"A - B 差异:        {diff}")
    print()

    if diff != 0:
        print("✓ ROUND 在公式里被实际执行了（A 与 B 结果不同）")
    else:
        print("✗ ROUND 未生效（A 与 B 结果相同，可能是 dead code）")

    print()
    print(f"A status: {result_a.status},  B status: {result_b.status}")

    # 同时验证修改后的公式（DB 里 4 条）能被 parser 正常解析
    print()
    print("=" * 70)
    print("DB 4 条规则公式 parser 验证")
    print("=" * 70)
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.core.config import settings
    from app.models.models import ReconAuditDetail
    engine = create_engine(settings.DATABASE_URL)
    db = Session(engine)
    rules = db.query(ReconAuditDetail).filter(
        ReconAuditDetail.rule_no.in_(["610", "611", "612", "613"])
    ).all()
    for r in rules:
        try:
            eq = FormulaParser().parse(r.standardized_formula)
            has_round = "ROUND" in r.standardized_formula
            print(f"  UFA-{r.rule_no}: parser OK, ROUND={'YES' if has_round else 'NO'}")
        except Exception as e:
            print(f"  UFA-{r.rule_no}: parser FAIL - {e}")


if __name__ == "__main__":
    main()
