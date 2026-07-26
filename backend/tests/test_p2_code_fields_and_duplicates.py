"""P2: identifier string compare + duplicate UFA key exposure."""

from decimal import Decimal

from app.services.ufa.address import ExtractedField
from fund_extractor.reconciliation.evaluator import FormulaEvaluator
from fund_extractor.reconciliation.formula_semantics import is_code_field_text
from fund_extractor.ufa.store import UFAStore


class TestCodeFieldHelpers:
    def test_detects_code_keywords(self):
        assert is_code_field_text("基金主代码") is True
        assert is_code_field_text("2.1 基金基本情况_下属分级基金的交易代码_（份额二）") is True
        assert is_code_field_text("股票投资_本期末") is False


class TestCodeStringEquality:
    def test_preserves_leading_zeros_and_passes(self):
        store = UFAStore()
        store.add(ExtractedField(
            table_name="T", item="基金主代码",
            raw_value="001071", numeric_value=None,
            ufa="中报_2.1 基金基本情况_基金主代码_（份额二）",
        ))
        store.add(ExtractedField(
            table_name="T", item="基金主代码",
            raw_value="001071", numeric_value=None,
            ufa="四季报_2 基金产品概况_基金主代码_（份额二）",
        ))
        result = FormulaEvaluator().evaluate_formula(
            "中报_2.1 基金基本情况_基金主代码_（份额二） = "
            "四季报_2 基金产品概况_基金主代码_（份额二）",
            store,
        )
        assert result.status == "pass"
        assert result.left_value == "001071"
        assert result.right_value == "001071"
        assert "字符串" in (result.message or "")

    def test_leading_zero_mismatch_fails(self):
        store = UFAStore()
        store.add(ExtractedField(
            table_name="T", item="基金主代码",
            raw_value="001071", numeric_value=None,
            ufa="中报_基金主代码",
        ))
        store.add(ExtractedField(
            table_name="T", item="基金主代码",
            raw_value="1071", numeric_value=None,
            ufa="四季报_基金主代码",
        ))
        result = FormulaEvaluator().evaluate_formula(
            "中报_基金主代码 = 四季报_基金主代码",
            store,
        )
        assert result.status == "failed"
        assert result.left_value == "001071"
        assert result.right_value == "1071"

    def test_decimal_path_would_have_collapsed_zeros(self):
        """Regression: Decimal('001071') == Decimal('1071'); string path must not."""
        assert Decimal("001071") == Decimal("1071")
        store = UFAStore()
        store.add(ExtractedField(
            table_name="T", item="交易代码",
            raw_value="001071", numeric_value=None, ufa="左_交易代码",
        ))
        store.add(ExtractedField(
            table_name="T", item="交易代码",
            raw_value="1071", numeric_value=None, ufa="右_交易代码",
        ))
        result = FormulaEvaluator().evaluate_formula("左_交易代码 = 右_交易代码", store)
        assert result.status == "failed"


class TestDuplicateTracking:
    def test_numeric_conflict_recorded(self):
        store = UFAStore()
        store.add(ExtractedField(
            table_name="T", item="A", raw_value="1",
            numeric_value=Decimal("1"), ufa="KEY",
        ))
        store.add(ExtractedField(
            table_name="T", item="A", raw_value="2",
            numeric_value=Decimal("2"), ufa="KEY",
        ))
        assert store.duplicate_count == 1
        assert store.get("KEY") == Decimal("1")
        details = store.duplicate_details()
        assert details[0]["ufa"] == "KEY"
        assert details[0]["kept"] == "1"
        assert details[0]["ignored"] == "2"

    def test_code_raw_conflict_recorded(self):
        store = UFAStore()
        store.add(ExtractedField(
            table_name="T", item="基金主代码",
            raw_value="001071", numeric_value=None, ufa="CODE",
        ))
        store.add(ExtractedField(
            table_name="T", item="基金主代码",
            raw_value="013620", numeric_value=None, ufa="CODE",
        ))
        assert store.duplicate_count == 1
        assert store.get_raw("CODE") == "001071"

    def test_number_then_dash_placeholder_not_duplicate(self):
        """附注表常见：同地址先抽到金额，再抽到「-」占位，不应触发 EXTRACT-001。"""
        store = UFAStore()
        store.add(ExtractedField(
            table_name="T", item="等于：本金",
            raw_value="555,511,509.65",
            numeric_value=Decimal("555511509.65"),
            ufa="6.4.7.1 货币资金_等于：本金_本期末",
        ))
        store.add(ExtractedField(
            table_name="T", item="等于：本金",
            raw_value="-",
            numeric_value=None,
            ufa="6.4.7.1 货币资金_等于：本金_本期末",
        ))
        assert store.duplicate_count == 0
        assert store.get("6.4.7.1 货币资金_等于：本金_本期末") == Decimal("555511509.65")

    def test_dash_then_number_not_duplicate_and_upgrades_raw(self):
        store = UFAStore()
        store.add(ExtractedField(
            table_name="T", item="本金",
            raw_value="—", numeric_value=None, ufa="KEY",
        ))
        store.add(ExtractedField(
            table_name="T", item="本金",
            raw_value="1,234.00",
            numeric_value=Decimal("1234.00"),
            ufa="KEY",
        ))
        assert store.duplicate_count == 0
        assert store.get("KEY") == Decimal("1234.00")
        assert store.get_raw("KEY") == "1,234.00"

    def test_duplicate_details_shape_for_issue_message(self):
        store = UFAStore()
        store.add(ExtractedField(
            table_name="T", item="A", raw_value="1",
            numeric_value=Decimal("1"), ufa="DUP",
        ))
        store.add(ExtractedField(
            table_name="T", item="A", raw_value="9",
            numeric_value=Decimal("9"), ufa="DUP",
        ))
        details = store.duplicate_details()
        key_bits = [
            f"{d.get('ufa')} ({d.get('kept')}≠{d.get('ignored')})"
            for d in details
        ]
        msg = f"duplicate UFA values ignored: {store.duplicate_count}；keys: {', '.join(key_bits)}"
        assert "DUP" in msg
        assert "1≠9" in msg


class TestPersistenceMarksCodeFields:
    def test_field_rows_null_numeric_for_codes(self):
        from app.services.ufa.extraction_fields import field_rows_for_persistence

        rows = field_rows_for_persistence([
            ExtractedField(
                table_name="T", item="基金主代码",
                raw_value="001071", numeric_value=Decimal("1071"),
                ufa="T_基金主代码",
            ),
        ])
        assert rows[0]["is_code_field"] is True
        assert rows[0]["numeric_value"] is None
        assert rows[0]["raw_value"] == "001071"
        assert rows[0]["extra"]["value_type"] == "code"


class TestExtractIssueSeverity:
    def test_extract_001_does_not_enter_auditor_issue_list(self):
        from types import SimpleNamespace

        from app.services.channel_u_service import _reconciliation_results_to_issues

        row = SimpleNamespace(
            id=None,
            status="skipped",
            severity="info",
            rule_code="UFA-EXTRACT-001",
            rule_name="x",
            formula="",
            left_value=None,
            right_value=None,
            diff_value=None,
            message="duplicate UFA values ignored: 2；keys: A (1≠2)",
            source_table_index=None,
            run=SimpleNamespace(scope="current"),
        )
        assert _reconciliation_results_to_issues([row]) == []