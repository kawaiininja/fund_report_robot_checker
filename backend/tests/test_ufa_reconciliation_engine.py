"""Phase 2 AST reconciliation tests."""

from decimal import Decimal
from pathlib import Path

from app.services.ufa.address import ExtractedField
from fund_extractor.reconciliation.engine import ReconciliationEngine
from fund_extractor.reconciliation.models import ReconciliationRule
from app.services.ufa.pg_data_loader import PostgresDataLoader
from app.services.ufa.pg_sink import PostgresReconciliationSink
from app.services.ufa.store import UFAStore
from fund_extractor.reconciliation.evaluator import FormulaEvaluator
from tests.conftest import seed_fund, seed_report


def test_formula_evaluator_passes_simple_equation():
    store = UFAStore()
    store.add(ExtractedField(table_name="T", item="A", period="本年度", raw_value="100", numeric_value=Decimal("100"), ufa="A"))
    store.add(ExtractedField(table_name="T", item="B", period="本年度", raw_value="100", numeric_value=Decimal("100"), ufa="B"))

    result = FormulaEvaluator().evaluate_formula("A = B", store)
    assert result.status == "pass"


def test_formula_evaluator_reports_missing_field():
    store = UFAStore()
    result = FormulaEvaluator().evaluate_formula("MISSING = 1", store)
    assert result.status == "field_missing"
    assert "MISSING" in result.missing_fields


def test_prefixed_lookup_hits_pg_native_key_order():
    """Regression: 带「去年报_」前缀的公式 token 必须命中 PG 落库的「项目_期间」原序 key。

    formula_alias 的尾部重排序曾把 _实收基金本年度 改写成 _本年度_实收基金，
    与 PG 提取的原序 key 不符，导致跨期勾稽大批量伪 field_missing（UFA-113 等 31 条）。
    """
    store = UFAStore()
    store.add(ExtractedField(
        table_name="7.3 净资产变动表",
        item="一、上期期末净资产",
        period="实收基金本年度",
        raw_value="1,936,977,319.44",
        numeric_value=Decimal("1936977319.44"),
        ufa="去年年报_7.3 净资产变动表_一、上期期末净资产_实收基金本年度",
    ))

    token = "去年报_7.3 净资产变动表_一、上期期末净资产_实收基金本年度"
    assert store.get_by_formula_token(token) == Decimal("1936977319.44")
    assert store.has_field(token)


def test_formula_alias_remaps_annual_chapter_on_semi_current_side():
    """Regression: 中报提取为 6.3 时，当期侧公式写 7.3 仍须命中。"""
    store = UFAStore()
    store.add(ExtractedField(
        table_name="6.3 净资产变动表",
        item="一、上期期末净资产",
        period="实收基金上年度",
        raw_value="10",
        numeric_value=Decimal("10"),
        ufa="6.3 净资产变动表_一、上期期末净资产_实收基金上年度",
    ))
    token = "7.3 净资产变动表_一、上期期末净资产_实收基金上年度"
    assert store.get_by_formula_token(token) == Decimal("10")
    assert store.has_field(token)


def test_formula_alias_does_not_remap_history_prefix_chapters():
    """历史前缀键保持年报章号，不得被改写成中报 6.x。"""
    store = UFAStore()
    store.add(ExtractedField(
        table_name="7.3 净资产变动表",
        item="一、上期期末净资产",
        period="实收基金本年度",
        raw_value="20",
        numeric_value=Decimal("20"),
        ufa="去年年报_7.3 净资产变动表_一、上期期末净资产_实收基金本年度",
    ))
    # 若错误地把 去年报_7.3 改成 去年报_6.3，会 miss
    token = "去年报_7.3 净资产变动表_一、上期期末净资产_实收基金本年度"
    assert store.get_by_formula_token(token) == Decimal("20")
    assert store.get_by_formula_token(
        "去年报_6.3 净资产变动表_一、上期期末净资产_实收基金本年度"
    ) is None


def test_semi_cross_formula_evaluates_with_chapter_remap():
    """中报跨期：本期 7.3→6.3，去年报_7.3 保持年报章号。"""
    store = UFAStore()
    store.add(ExtractedField(
        table_name="6.3 净资产变动表",
        item="一、上期期末净资产",
        period="实收基金上年度",
        raw_value="10",
        numeric_value=Decimal("10"),
        ufa="6.3 净资产变动表_一、上期期末净资产_实收基金上年度",
    ))
    store.add(ExtractedField(
        table_name="7.3 净资产变动表",
        item="一、上期期末净资产",
        period="实收基金本年度",
        raw_value="10",
        numeric_value=Decimal("10"),
        ufa="去年年报_7.3 净资产变动表_一、上期期末净资产_实收基金本年度",
    ))
    result = FormulaEvaluator().evaluate_formula(
        "7.3 净资产变动表_一、上期期末净资产_实收基金上年度"
        " = 去年报_7.3 净资产变动表_一、上期期末净资产_实收基金本年度",
        store,
    )
    assert result.status == "pass"


def test_formula_alias_tolerates_date_paren_in_stored_key():
    """Regression: 提取键含「基金合同生效日（2015年5月15日）」日期括号，
    规则公式省略日期时必须仍能命中（UFA-194）。"""
    store = UFAStore()
    store.add(ExtractedField(
        table_name="10 开放式基金份额变动",
        item="基金合同生效日（2015年5月15日）基金份额总额",
        period="（份额一）",
        raw_value="1,331,612,088.67",
        numeric_value=Decimal("1331612088.67"),
        ufa="10 开放式基金份额变动_基金合同生效日（2015年5月15日）基金份额总额_（份额一）",
    ))

    token = "10 开放式基金份额变动_基金合同生效日基金份额总额_（份额一）"
    assert store.get_by_formula_token(token) == Decimal("1331612088.67")
    assert store.has_field(token)


def test_formula_alias_tolerates_fee_suffix_variation():
    """Regression: 同一费用科目跨年报标签在「银行汇划费/银行汇划费用」间变化，
    公式 token 与提取键的 费/费用 后缀差异不应导致 field_missing（UFA-182）。"""
    store = UFAStore()
    store.add(ExtractedField(
        table_name="7.4.7.18 其他费用",
        item="银行汇划费用",
        period="本年度",
        raw_value="1,223.86",
        numeric_value=Decimal("1223.86"),
        ufa="去年年报_7.4.7.18 其他费用_银行汇划费用_本年度",
    ))

    assert store.get_by_formula_token(
        "去年报_7.4.7.18 其他费用_银行汇划费_本年度"
    ) == Decimal("1223.86")
    assert store.has_field("去年报_7.4.7.18 其他费用_银行汇划费_本年度")


def test_min_formula_picks_lower_of_realized_and_total():
    """期末可供分配利润 = min(已实现部分, 未分配利润合计)（UFA-521/522/531/532 孰低口径）。"""
    store = UFAStore()
    fields = (
        ("3.1 主要会计数据和财务指标_期末可供分配利润_上年度（份额一）", "3277665329.53"),
        ("中报_6.4.7.8 未分配利润_（份额一）_上年度末_已实现部分", "3322758460.44"),
        ("中报_6.4.7.8 未分配利润_（份额一）_上年度末_未分配利润合计", "3277665329.53"),
    )
    for ufa, raw in fields:
        store.add(ExtractedField(
            table_name=ufa, item=ufa, period="",
            raw_value=raw, numeric_value=Decimal(raw), ufa=ufa,
        ))

    formula = (
        "3.1 主要会计数据和财务指标_期末可供分配利润_上年度（份额一）"
        " = MIN(中报_6.4.7.8 未分配利润（份额一）_上年度末_已实现部分"
        ", 中报_6.4.7.8 未分配利润（份额一）_上年度末_未分配利润合计)"
    )
    result = FormulaEvaluator().evaluate_formula(formula, store)
    assert result.status == "pass"


def test_formula_alias_still_reorders_when_reordered_key_exists():
    """重排序兼容路径不得破坏：库里是「期间_项目」序时仍应命中。"""
    store = UFAStore()
    store.add(ExtractedField(
        table_name="7.4.7.2 交易性金融资产",
        item="股票",
        period="本年度_公允价值",
        raw_value="100",
        numeric_value=Decimal("100"),
        ufa="7.4.7.2 交易性金融资产_股票_本年度_公允价值",
    ))

    assert store.get_by_formula_token(
        "7.4.7.2 交易性金融资产_股票_公允价值本年度"
    ) == Decimal("100")


def test_postgres_loader_round_trip(db):
    fund = seed_fund(db, code="001")
    report = seed_report(db, fund=fund)

    from app.models.models import UFAExtractionRun, UFAFieldValue

    extract_run = UFAExtractionRun(
        report_id=report.id,
        fund_code="001",
        report_type="年报",
        period="2025",
        source_file="x.docx",
        status="success",
    )
    db.add(extract_run)
    db.flush()
    db.add(UFAFieldValue(
        run_id=extract_run.id,
        report_id=report.id,
        category="T",
        ufa_address="TOKEN",
        label="item",
        raw_value="1",
        numeric_value=Decimal("1"),
        extra={
            "table_name": "T",
            "project": "item",
            "period_label": "本年度",
            "ufa": "TOKEN",
        },
    ))
    db.flush()

    store = PostgresDataLoader(db).load_store(str(extract_run.id))
    assert store.get("TOKEN") == Decimal("1")


def test_engine_skips_cross_period_rules_for_new_funds(db):
    fund = seed_fund(db, code="040002", name="新基金")
    report = seed_report(db, fund=fund, report_type="年报")

    from app.models.models import UFAExtractionRun, UFAFieldValue

    extract_run = UFAExtractionRun(
        report_id=report.id,
        fund_code="040002",
        report_type="年报",
        period="2025",
        source_file="new_fund.docx",
        status="success",
    )
    db.add(extract_run)
    db.flush()

    db.add(UFAFieldValue(
        run_id=extract_run.id,
        report_id=report.id,
        category="T",
        ufa_address="A",
        label="item A",
        raw_value="100",
        numeric_value=Decimal("100"),
        extra={"table_name": "T", "project": "A", "period_label": "本年度", "ufa": "A"},
    ))
    db.flush()

    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, report.id),
    )
    cross_rule = ReconciliationRule(
        formula="A = 去年年报_A",
        rule_no="NEWFUND-01",
        rule_sheet="T",
    )

    summary = engine.reconcile_run(
        extract_run_id=str(extract_run.id),
        rules=[cross_rule],
        scope="all",
        is_new_fund=True,
    )
    engine.close()

    assert summary.rules_total == 1
    assert summary.rules_skipped == 1
    assert summary.rules_passed == 0
    assert summary.rules_failed == 0

    from app.models.models import UFAReconciliationResult
    result = db.query(UFAReconciliationResult).filter_by(run_id=summary.recon_run_id).first()
    assert result is not None
    assert result.status == "skipped"
    assert result.message == "新基金豁免跨期对比"


def test_engine_skips_cross_rule_when_report_type_not_applicable(db):
    """Regression: applicable_report_types=["年报"] 的跨期规则在中报上必须跳过。

    UFA-197/198 把「报告期末份额」与「四季报_期末份额」等值比对：年报场景
    四季报与年报同为 12-31 口径成立；中报场景四季报落在去年 12-31，与中报
    期末（06-30）相差半年，份额正常变动即产生伪 failed（2 条 danger）。
    """
    fund = seed_fund(db, code="001071")
    semi = seed_report(db, fund=fund, report_type="semi")
    q4 = seed_report(db, fund=fund, report_type="q4")

    from app.models.models import UFAExtractionRun, UFAFieldValue, UFAReconciliationResult

    semi_run = UFAExtractionRun(
        report_id=semi.id, fund_code="001071", report_type="中报",
        period="2025", source_file="semi.docx", status="success",
    )
    q4_run = UFAExtractionRun(
        report_id=q4.id, fund_code="001071", report_type="季报",
        period="2024Q4", source_file="q4.docx", status="success",
    )
    db.add_all([semi_run, q4_run])
    db.flush()

    db.add(UFAFieldValue(
        run_id=semi_run.id, report_id=semi.id, category="2.1",
        ufa_address="2.1 基金基本情况_报告期末下属分级基金的份额总额_（份额二）",
        label="报告期末下属分级基金的份额总额", raw_value="632,366,407.60",
        numeric_value=Decimal("632366407.60"),
        extra={"table_name": "2.1 基金基本情况", "project": "报告期末下属分级基金的份额总额",
               "period_label": "",
               "ufa": "2.1 基金基本情况_报告期末下属分级基金的份额总额_（份额二）"},
    ))
    db.add(UFAFieldValue(
        run_id=q4_run.id, report_id=q4.id, category="2",
        ufa_address="2 基金产品概况_报告期末下属分级基金的份额总额_（份额二）",
        label="报告期末下属分级基金的份额总额", raw_value="632,366,407.60",
        numeric_value=Decimal("632366407.60"),
        extra={"table_name": "2 基金产品概况", "project": "报告期末下属分级基金的份额总额",
               "period_label": "",
               "ufa": "2 基金产品概况_报告期末下属分级基金的份额总额_（份额二）"},
    ))
    db.flush()

    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, semi.id),
    )
    summary = engine.reconcile_run(
        extract_run_id=str(semi_run.id),
        rules=[
            ReconciliationRule(
                formula=(
                    "2.1 基金基本情况_报告期末下属分级基金的份额总额_（份额二）"
                    " = 四季报_2 基金产品概况_报告期末下属分级基金的份额总额_（份额二）"
                ),
                rule_no="197",
                rule_sheet="跨期勾稽",
                applicable_report_types=["年报"],
            ),
        ],
        scope="cross",
    )
    engine.close()

    assert summary.rules_failed == 0
    assert summary.rules_passed == 0
    assert summary.rules_skipped == 1
    row = (
        db.query(UFAReconciliationResult)
        .filter_by(run_id=summary.recon_run_id)
        .one()
    )
    assert row.status == "skipped"
    assert "报告类型" in row.message


def test_engine_skips_annual_period_rules_on_semi_report(db):
    """Regression: 3.1 年报重述规则（本期_X_上年度 = 去年报_X_本年度）在中报上
    没有对应期间列，左侧只会落入 placeholder 0 产生伪 failed（37 条伪 danger）。
    中报/季报应跳过「本年度/上年度/前年度」结尾的本期侧规则。"""
    fund = seed_fund(db, code="001071")
    semi = seed_report(db, fund=fund, report_type="semi")
    annual_2023 = seed_report(db, fund=fund, report_type="annual")

    from app.models.models import UFAExtractionRun, UFAFieldValue, UFAReconciliationResult

    semi_run = UFAExtractionRun(
        report_id=semi.id, fund_code="001071", report_type="中报",
        period="2024", source_file="semi.docx", status="success",
    )
    annual_run = UFAExtractionRun(
        report_id=annual_2023.id, fund_code="001071", report_type="年报",
        period="2023", source_file="annual.docx", status="success",
    )
    db.add_all([semi_run, annual_run])
    db.flush()

    db.add(UFAFieldValue(
        run_id=semi_run.id, report_id=semi.id, category="3.1",
        ufa_address="3.1 主要会计数据和财务指标_（份额一）_本期已实现收益_本期",
        label="本期已实现收益", raw_value="100", numeric_value=Decimal("100"),
        extra={"table_name": "3.1 主要会计数据和财务指标", "project": "本期已实现收益",
               "period_label": "本期",
               "ufa": "3.1 主要会计数据和财务指标_（份额一）_本期已实现收益_本期"},
    ))
    db.add(UFAFieldValue(
        run_id=annual_run.id, report_id=annual_2023.id, category="3.1",
        ufa_address="3.1 主要会计数据和财务指标_（份额一）_本期已实现收益_本年度",
        label="本期已实现收益", raw_value="100", numeric_value=Decimal("100"),
        extra={"table_name": "3.1 主要会计数据和财务指标", "project": "本期已实现收益",
               "period_label": "本年度",
               "ufa": "3.1 主要会计数据和财务指标_（份额一）_本期已实现收益_本年度"},
    ))
    db.flush()

    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, semi.id),
    )
    summary = engine.reconcile_run(
        extract_run_id=str(semi_run.id),
        rules=[
            ReconciliationRule(
                formula=(
                    "3.1 主要会计数据和财务指标_本期已实现收益_上年度（份额一）"
                    " = 去年报_3.1 主要会计数据和财务指标_本期已实现收益_本年度（份额一）"
                ),
                rule_no="13",
                rule_sheet="跨期勾稽",
            ),
        ],
        scope="cross",
    )
    engine.close()

    assert summary.rules_failed == 0
    assert summary.rules_skipped == 1
    row = (
        db.query(UFAReconciliationResult)
        .filter_by(run_id=summary.recon_run_id)
        .one()
    )
    assert row.status == "skipped"
    assert "年度期间" in row.message


def test_engine_skips_glued_annual_period_rules_on_semi_report(db):
    """Regression: 粘合式期间标签（实收基金上年度，期间前无下划线）在中报上
    也必须跳过。2024 中报跨期 run 曾因此漏检 25 条伪 failed：
    中报 6.3「上年度」列是上年同期可比期间（2023H1），与年报「本年度」
    （2023 全年）口径天然不等；6.4.7.2 附注在中报无上年度列，左侧落
    placeholder 0。规则语言无 一中报_ 前缀，同比 H1 比对不可表达，
    故粘合式 上年度/前年度 标签在中报/季报一律跳过年报专用跨期勾稽。"""
    fund = seed_fund(db, code="001071")
    semi = seed_report(db, fund=fund, report_type="semi")
    annual_2023 = seed_report(db, fund=fund, report_type="annual")

    from app.models.models import UFAExtractionRun, UFAFieldValue, UFAReconciliationResult

    semi_run = UFAExtractionRun(
        report_id=semi.id, fund_code="001071", report_type="中报",
        period="2024", source_file="semi.docx", status="success",
    )
    annual_run = UFAExtractionRun(
        report_id=annual_2023.id, fund_code="001071", report_type="年报",
        period="2023", source_file="annual.docx", status="success",
    )
    db.add_all([semi_run, annual_run])
    db.flush()

    # 中报 6.3 净资产变动表「上年度」列真实存在（2023H1 可比期间口径）
    db.add(UFAFieldValue(
        run_id=semi_run.id, report_id=semi.id, category="6.3",
        ufa_address="6.3 净资产变动表_三、本期增减变动额（减少以“-”号填列）_实收基金上年度",
        label="三、本期增减变动额（减少以“-”号填列）", raw_value="550,870,149.76",
        numeric_value=Decimal("550870149.76"),
        extra={"table_name": "6.3 净资产变动表", "project": "三、本期增减变动额（减少以“-”号填列）",
               "period_label": "上年度",
               "ufa": "6.3 净资产变动表_三、本期增减变动额（减少以“-”号填列）_实收基金上年度"},
    ))
    # 年报 7.3「本年度」列（2023 全年口径）
    db.add(UFAFieldValue(
        run_id=annual_run.id, report_id=annual_2023.id, category="7.3",
        ufa_address="7.3 净资产变动表_三、本期增减变动额（减少以“-”号填列）_实收基金本年度",
        label="三、本期增减变动额（减少以“-”号填列）", raw_value="590,554,661.12",
        numeric_value=Decimal("590554661.12"),
        extra={"table_name": "7.3 净资产变动表", "project": "三、本期增减变动额（减少以“-”号填列）",
               "period_label": "本年度",
               "ufa": "7.3 净资产变动表_三、本期增减变动额（减少以“-”号填列）_实收基金本年度"},
    ))
    db.flush()

    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, semi.id),
    )
    summary = engine.reconcile_run(
        extract_run_id=str(semi_run.id),
        rules=[
            ReconciliationRule(
                formula=(
                    "7.3 净资产变动表_三、本期增减变动额（减少以“-”号填列）_实收基金上年度"
                    " = 去年报_7.3 净资产变动表_三、本期增减变动额（减少以“-”号填列）_实收基金本年度"
                ),
                rule_no="115",
                rule_sheet="跨期勾稽",
            ),
            ReconciliationRule(
                formula=(
                    "7.4.7.2 交易性金融资产_股票_成本上年度"
                    " = 去年报_7.4.7.2 交易性金融资产_股票_成本本年度"
                ),
                rule_no="142",
                rule_sheet="跨期勾稽",
            ),
        ],
        scope="cross",
    )
    engine.close()

    assert summary.rules_failed == 0
    assert summary.rules_skipped == 2
    rows = (
        db.query(UFAReconciliationResult)
        .filter_by(run_id=summary.recon_run_id)
        .all()
    )
    assert all(r.status == "skipped" for r in rows)
    assert all("年度期间" in (r.message or "") for r in rows)


def test_engine_keeps_glued_current_year_continuity_rule_on_semi(db):
    """中报 6.3「本年度」列即本期，粘合式 本年度 结尾的连续性勾稽
    （本期期初 = 去年报本期期末）在中报上合法，必须保留评估并 pass。"""
    fund = seed_fund(db, code="001071")
    semi = seed_report(db, fund=fund, report_type="semi")
    annual_2023 = seed_report(db, fund=fund, report_type="annual")

    from app.models.models import UFAExtractionRun, UFAFieldValue, UFAReconciliationResult

    semi_run = UFAExtractionRun(
        report_id=semi.id, fund_code="001071", report_type="中报",
        period="2024", source_file="semi.docx", status="success",
    )
    annual_run = UFAExtractionRun(
        report_id=annual_2023.id, fund_code="001071", report_type="年报",
        period="2023", source_file="annual.docx", status="success",
    )
    db.add_all([semi_run, annual_run])
    db.flush()

    db.add(UFAFieldValue(
        run_id=semi_run.id, report_id=semi.id, category="6.3",
        ufa_address="6.3 净资产变动表_二、本期期初净资产_实收基金本年度",
        label="二、本期期初净资产", raw_value="2,527,531,980.56",
        numeric_value=Decimal("2527531980.56"),
        extra={"table_name": "6.3 净资产变动表", "project": "二、本期期初净资产",
               "period_label": "本年度",
               "ufa": "6.3 净资产变动表_二、本期期初净资产_实收基金本年度"},
    ))
    db.add(UFAFieldValue(
        run_id=annual_run.id, report_id=annual_2023.id, category="7.3",
        ufa_address="7.3 净资产变动表_四、本期期末净资产_实收基金本年度",
        label="四、本期期末净资产", raw_value="2,527,531,980.56",
        numeric_value=Decimal("2527531980.56"),
        extra={"table_name": "7.3 净资产变动表", "project": "四、本期期末净资产",
               "period_label": "本年度",
               "ufa": "7.3 净资产变动表_四、本期期末净资产_实收基金本年度"},
    ))
    db.flush()

    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, semi.id),
    )
    summary = engine.reconcile_run(
        extract_run_id=str(semi_run.id),
        rules=[
            ReconciliationRule(
                formula=(
                    "7.3 净资产变动表_二、本期期初净资产_实收基金本年度"
                    " = 去年报_7.3 净资产变动表_四、本期期末净资产_实收基金本年度"
                ),
                rule_no="607",
                rule_sheet="跨期勾稽",
            ),
        ],
        scope="cross",
    )
    engine.close()

    assert summary.rules_failed == 0
    assert summary.rules_skipped == 0
    assert summary.rules_passed == 1


def test_engine_evaluates_main_code_vs_primary_trading_code(db):
    """Regression: UFA-555 主代码 = 主份额交易代码 应评估为 pass。

    语义校验器曾以 code_field_mismatch 把这类跨字段代码比对一刀切拦成
    formula_parse_failed（4 条）。基金主代码本质上就是主份额的交易代码，
    等值比对有业务意义，应放行并按字符串等值评估。
    """
    fund = seed_fund(db, code="001071")
    semi = seed_report(db, fund=fund, report_type="semi")
    prev_semi = seed_report(db, fund=fund, report_type="prev_semi")
    q4 = seed_report(db, fund=fund, report_type="q4")

    from app.models.models import UFAExtractionRun, UFAFieldValue, UFAReconciliationResult

    semi_run = UFAExtractionRun(
        report_id=semi.id, fund_code="001071", report_type="中报",
        period="2025", source_file="semi.docx", status="success",
    )
    prev_semi_run = UFAExtractionRun(
        report_id=prev_semi.id, fund_code="001071", report_type="中报",
        period="2024", source_file="prev_semi.docx", status="success",
    )
    q4_run = UFAExtractionRun(
        report_id=q4.id, fund_code="001071", report_type="季报",
        period="2024Q4", source_file="q4.docx", status="success",
    )
    db.add_all([semi_run, prev_semi_run, q4_run])
    db.flush()

    db.add(UFAFieldValue(
        run_id=semi_run.id, report_id=semi.id, category="2.1",
        ufa_address="2.1 基金基本情况_基金主代码_（份额一）",
        label="基金主代码", raw_value="001071", numeric_value=None,
        extra={"table_name": "2.1 基金基本情况", "project": "基金主代码",
               "period_label": "",
               "ufa": "2.1 基金基本情况_基金主代码_（份额一）"},
    ))
    db.add(UFAFieldValue(
        run_id=prev_semi_run.id, report_id=prev_semi.id, category="2.1",
        ufa_address="2.1 基金基本情况_基金主代码_（份额一）",
        label="基金主代码", raw_value="001071", numeric_value=None,
        extra={"table_name": "2.1 基金基本情况", "project": "基金主代码",
               "period_label": "",
               "ufa": "2.1 基金基本情况_基金主代码_（份额一）"},
    ))
    db.add(UFAFieldValue(
        run_id=q4_run.id, report_id=q4.id, category="2",
        ufa_address="2 基金产品概况_下属分级基金的交易代码_（份额一）",
        label="下属分级基金的交易代码", raw_value="001071", numeric_value=None,
        extra={"table_name": "2 基金产品概况", "project": "下属分级基金的交易代码",
               "period_label": "",
               "ufa": "2 基金产品概况_下属分级基金的交易代码_（份额一）"},
    ))
    db.flush()

    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, semi.id),
    )
    summary = engine.reconcile_run(
        extract_run_id=str(semi_run.id),
        rules=[
            ReconciliationRule(
                formula=(
                    "中报_2.1 基金基本情况_基金主代码_（份额一）"
                    " = 四季报_2 基金产品概况_下属分级基金的交易代码_（份额一）"
                ),
                rule_no="555",
                rule_sheet="跨期勾稽",
            ),
        ],
        scope="cross",
    )
    engine.close()

    assert summary.rules_failed == 0
    assert summary.rules_passed == 1
    row = (
        db.query(UFAReconciliationResult)
        .filter_by(run_id=summary.recon_run_id)
        .one()
    )
    assert row.status == "pass"


def test_engine_current_scope_evaluates_q1_prefixed_formulas(db):
    """Regression: 季报当期勾稽写成「一季报_…」时，current scope 应产出可评估结果。"""
    fund = seed_fund(db, code="001071")
    report = seed_report(db, fund=fund, report_type="q1")

    from app.models.models import UFAExtractionRun, UFAFieldValue, UFAReconciliationResult

    extract_run = UFAExtractionRun(
        report_id=report.id,
        fund_code="001071",
        report_type="季报",
        period="2026Q1",
        source_file="q1.docx",
        status="success",
    )
    db.add(extract_run)
    db.flush()
    for ufa, raw in (
        ("5.1 报告期末基金资产组合情况_其他资产_金额", "100"),
        ("5.11.3 其他资产构成_合计_金额（元）", "100"),
    ):
        db.add(UFAFieldValue(
            run_id=extract_run.id,
            report_id=report.id,
            category=ufa.split("_", 1)[0],
            ufa_address=ufa,
            label=ufa,
            raw_value=raw,
            numeric_value=Decimal(raw),
            extra={
                "table_name": ufa.split("_", 1)[0],
                "project": ufa,
                "period_label": "",
                "ufa": ufa,
            },
        ))
    db.flush()

    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, report.id),
    )
    summary = engine.reconcile_run(
        extract_run_id=str(extract_run.id),
        rules=[
            ReconciliationRule(
                formula=(
                    "一季报_5.1 报告期末基金资产组合情况_其他资产_金额"
                    " = 一季报_5.11.3 其他资产构成_合计_金额（元）"
                ),
                rule_no="441",
                rule_sheet="当期勾稽",
                remark="一季报",
            ),
            ReconciliationRule(
                formula=(
                    "二季报_5.1 报告期末基金资产组合情况_其他资产_金额"
                    " = 二季报_5.11.3 其他资产构成_合计_金额（元）"
                ),
                rule_no="449",
                rule_sheet="当期勾稽",
                remark="二季报",
            ),
        ],
        scope="current",
    )
    engine.close()

    assert summary.rules_total >= 1
    assert summary.rules_passed == 1
    rows = (
        db.query(UFAReconciliationResult)
        .filter_by(run_id=summary.recon_run_id)
        .all()
    )
    by_code = {r.rule_code: r.status for r in rows}
    assert by_code.get("UFA-441") == "pass"
    assert "UFA-449" not in by_code



def _si_field(ufa: str, value: str) -> ExtractedField:
    return ExtractedField(
        table_name="T", item=ufa, period="", raw_value=value,
        numeric_value=Decimal(value), ufa=ufa,
    )


def test_compounding_continuity_rule_passes_consistent_data():
    """规则610族：(1+本期累计)/(1+去年报累计)-1 = 过去六个月，数据自洽时通过."""
    si = "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_自基金合同生效起至今_份额净值增长率"
    m6 = "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_过去六个月_份额净值增长率"
    store = UFAStore()
    store.add(_si_field(si, "2.1860"))
    store.add(_si_field(f"去年报_{si}", "2.0330"))
    store.add(_si_field(m6, "0.0504"))

    formula = f"(1 + {si}) / (1 + 去年报_{si}) - 1 = {m6}"
    result = FormulaEvaluator(tolerance=Decimal("0.05")).evaluate_formula(formula, store)
    assert result.status == "pass"


def test_compounding_continuity_rule_fails_inconsistent_data():
    """同一规则在累计值与窗口收益不自洽时必须 failed（防止规则形同虚设）."""
    si = "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_自基金合同生效起至今_份额净值增长率"
    m6 = "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）_过去六个月_份额净值增长率"
    store = UFAStore()
    store.add(_si_field(si, "2.5000"))  # 累计跳变，与窗口收益不符
    store.add(_si_field(f"去年报_{si}", "2.0330"))
    store.add(_si_field(m6, "0.0504"))

    formula = f"(1 + {si}) / (1 + 去年报_{si}) - 1 = {m6}"
    result = FormulaEvaluator(tolerance=Decimal("0.05")).evaluate_formula(formula, store)
    assert result.status == "failed"


def test_engine_cross_scope_evaluates_semi_self_prefixed_rule(db):
    """G-中报 生成规则在中报 cross run 中必须真正评估，而非误跳「缺失前缀: 中报」。

    2024 中报（ae0df05e）实跑：UFA-G-中报-192 被 skip「缺失前缀: 中报」，
    年报编号 UFA-192 重复跑出 pass。修复后 中报_ 挂本期别名参与评估。
    """
    from app.models.models import UFAExtractionRun, UFAFieldValue, UFAReconciliationResult

    fund = seed_fund(db, code="001071")
    semi = seed_report(db, fund=fund, report_type="semi")
    annual = seed_report(db, fund=fund, report_type="annual")

    semi_run = UFAExtractionRun(
        report_id=semi.id, fund_code="001071", report_type="中报",
        period="2024", source_file="semi.docx", status="success",
    )
    annual_run = UFAExtractionRun(
        report_id=annual.id, fund_code="001071", report_type="年报",
        period="2023", source_file="annual.docx", status="success",
    )
    db.add_all([semi_run, annual_run])
    db.flush()

    db.add(UFAFieldValue(
        run_id=semi_run.id, report_id=semi.id, category="7.1",
        ufa_address="7.1 期末基金资产组合情况_合计_占基金总资产的比例",
        label="合计", raw_value="1.0000", numeric_value=Decimal("1"),
        extra={"table_name": "7.1 期末基金资产组合情况", "project": "合计",
               "period_label": "占基金总资产的比例",
               "ufa": "7.1 期末基金资产组合情况_合计_占基金总资产的比例"},
    ))
    db.add(UFAFieldValue(
        run_id=annual_run.id, report_id=annual.id, category="8.1",
        ufa_address="8.1 期末基金资产组合情况_合计_占基金总资产的比例",
        label="合计", raw_value="1.0000", numeric_value=Decimal("1"),
        extra={"table_name": "8.1 期末基金资产组合情况", "project": "合计",
               "period_label": "占基金总资产的比例",
               "ufa": "8.1 期末基金资产组合情况_合计_占基金总资产的比例"},
    ))
    db.flush()

    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, semi.id),
    )
    summary = engine.reconcile_run(
        extract_run_id=str(semi_run.id),
        rules=[
            ReconciliationRule(
                formula=(
                    "中报_7.1 期末基金资产组合情况_合计_占基金总资产的比例"
                    " = 去年报_8.1 期末基金资产组合情况_合计_占基金总资产的比例"
                ),
                rule_no="G-中报-192",
                rule_sheet="跨期勾稽",
                applicable_report_types=["中报"],
            ),
        ],
        scope="cross",
    )
    engine.close()

    assert summary.rules_passed == 1
    assert summary.rules_skipped == 0
    row = (
        db.query(UFAReconciliationResult)
        .filter_by(run_id=summary.recon_run_id)
        .one()
    )
    assert row.status == "pass"
    assert "缺失前缀" not in (row.message or "")
