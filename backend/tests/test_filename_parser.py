"""文件名解析工具单元测试"""

import pytest
from app.utils.filename_parser import (
    FILENAME_PATTERN,
    REPORT_TYPE_PERIOD_END,
    REPORT_TYPE_LABELS,
    FUND_TYPE_FOLDER_MAP,
    fund_type_to_folder,
    DocumentClassifier,
    _resolve_report_type_by_keyword,
    _extract_fund_code,
    _extract_year,
)


class TestFilenamePattern:
    """文件名正则匹配测试"""

    def test_standard_annual(self):
        m = FILENAME_PATTERN.match("040008_annual_2025.pdf")
        assert m is not None
        assert m.group("code") == "040008"
        assert m.group("rtype") == "annual"
        assert m.group("rest") == "2025"

    def test_standard_q1(self):
        m = FILENAME_PATTERN.match("000011_q1_2025.docx")
        assert m is not None
        assert m.group("code") == "000011"
        assert m.group("rtype") == "q1"

    def test_extended_name(self):
        m = FILENAME_PATTERN.match("040008_semi_华安策略优选_2025.pdf")
        assert m is not None
        assert m.group("rest") == "华安策略优选_2025"

    def test_invalid_no_code(self):
        m = FILENAME_PATTERN.match("annual_2025.pdf")
        assert m is None

    def test_invalid_extension(self):
        m = FILENAME_PATTERN.match("040008_annual_2025.xlsx")
        assert m is None

    def test_case_insensitive(self):
        m = FILENAME_PATTERN.match("040008_Annual_2025.PDF")
        assert m is not None


class TestFundTypeToFolder:
    """基金类型→目录名映射测试"""

    def test_known_types(self):
        assert fund_type_to_folder("混合型") == "混合型"
        assert fund_type_to_folder("ETF指数型") == "指数型"
        assert fund_type_to_folder("QDII") == "QDII"

    def test_unknown_type_passthrough(self):
        assert fund_type_to_folder("REITs") == "REITs"

    def test_none_returns_uncategorized(self):
        assert fund_type_to_folder(None) == "未分类"

    def test_empty_returns_uncategorized(self):
        assert fund_type_to_folder("") == "未分类"
        assert fund_type_to_folder("  ") == "未分类"


class TestDocumentClassifierClassifyByFilename:
    """DocumentClassifier.classify_by_filename 测试"""

    def test_annual_report(self):
        result = DocumentClassifier.classify_by_filename("040008_annual_2025.pdf")
        assert result["fund_code"] == "040008"
        assert result["report_type"] == "annual"
        assert result["report_type_label"] == "年报"
        assert result["period_end"] == "2025-12-31"
        assert result["year"] == "2025"

    def test_q1_report(self):
        result = DocumentClassifier.classify_by_filename("000011_q1_2026.docx")
        assert result["fund_code"] == "000011"
        assert result["report_type"] == "q1"
        assert result["report_type_label"] == "一季报"
        assert result["period_end"] == "2026-03-31"

    def test_semi_report(self):
        result = DocumentClassifier.classify_by_filename("123456_semi_2025.pdf")
        assert result["report_type"] == "semi"
        assert result["report_type_label"] == "半年报"
        assert result["period_end"] == "2025-06-30"

    def test_no_year_in_filename(self):
        result = DocumentClassifier.classify_by_filename("040008_annual_report.pdf")
        assert result["fund_code"] == "040008"
        assert result["year"] == str(__import__("datetime").datetime.now().year)

    def test_empty_filename(self):
        assert DocumentClassifier.classify_by_filename("") == {}

    def test_unparseable_filename(self):
        assert DocumentClassifier.classify_by_filename("random_file.txt") == {}


class TestDocumentClassifierClassifyByContent:
    """DocumentClassifier.classify_by_content 测试"""

    def test_with_extracted_data(self):
        extracted = {
            "report_info": {
                "fund_name": "华安策略优选混合",
                "fund_type": "混合型",
                "report_type": "annual",
            }
        }
        result = DocumentClassifier.classify_by_content([], extracted)
        assert result["fund_name"] == "华安策略优选混合"
        assert result["fund_type"] == "混合型"
        assert result["report_type"] == "annual"

    def test_with_short_name(self):
        extracted = {"report_info": {"fund_short_name": "华安策略"}}
        result = DocumentClassifier.classify_by_content([], extracted)
        assert result["fund_name"] == "华安策略"

    def test_no_extracted_data(self):
        result = DocumentClassifier.classify_by_content([], None)
        assert result == {}

    def test_no_report_info(self):
        result = DocumentClassifier.classify_by_content([], {"other_key": 1})
        assert result == {}


class TestMappingCompleteness:
    """映射表完整性测试"""

    def test_all_report_types_have_period_end(self):
        for rtype in REPORT_TYPE_LABELS:
            assert rtype in REPORT_TYPE_PERIOD_END, f"{rtype} missing from REPORT_TYPE_PERIOD_END"

    def test_all_report_types_have_labels(self):
        for rtype in REPORT_TYPE_PERIOD_END:
            assert rtype in REPORT_TYPE_LABELS, f"{rtype} missing from REPORT_TYPE_LABELS"


class TestFuzzyFilenameMatching:
    """文件名模糊匹配测试"""

    def test_annual_keyword(self):
        result = DocumentClassifier.classify_by_filename("华夏成长000001_2025年年度报告.docx")
        assert result["fund_code"] == "000001"
        assert result["report_type"] == "annual"
        assert result["report_type_label"] == "年报"
        assert result["period_end"] == "2025-12-31"
        assert result["year"] == "2025"

    def test_annual_alias_nianbao(self):
        result = DocumentClassifier.classify_by_filename("000001_2025年报.pdf")
        assert result["fund_code"] == "000001"
        assert result["report_type"] == "annual"
        assert result["period_end"] == "2025-12-31"

    def test_semi_keyword(self):
        result = DocumentClassifier.classify_by_filename("2026年中期报告_040008.pdf")
        assert result["fund_code"] == "040008"
        assert result["report_type"] == "semi"
        assert result["report_type_label"] == "半年报"
        assert result["period_end"] == "2026-06-30"

    def test_semi_alias_bannianbao(self):
        result = DocumentClassifier.classify_by_filename("040008_2025半年报.docx")
        assert result["fund_code"] == "040008"
        assert result["report_type"] == "semi"
        assert result["period_end"] == "2025-06-30"

    def test_quarterly_keyword_defaults_to_q1(self):
        result = DocumentClassifier.classify_by_filename("某基金123456_2025年季度报告.docx")
        assert result["fund_code"] == "123456"
        assert result["report_type"] == "q1"
        assert result["report_type_label"] == "一季报"
        assert result["period_end"] == "2025-03-31"

    def test_quarterly_specific_quarter(self):
        result = DocumentClassifier.classify_by_filename("2025年二季度报告_000011.pdf")
        assert result["fund_code"] == "000011"
        assert result["report_type"] == "q2"
        assert result["report_type_label"] == "二季报"
        assert result["period_end"] == "2025-06-30"

    def test_quarterly_q_notation(self):
        result = DocumentClassifier.classify_by_filename("000011_q3_2025年季度报告.docx")
        assert result["fund_code"] == "000011"
        assert result["report_type"] == "q3"
        assert result["period_end"] == "2025-09-30"

    def test_fund_code_extracted_from_any_position(self):
        result = DocumentClassifier.classify_by_filename("年度报告_2024_998877.pdf")
        assert result["fund_code"] == "998877"
        assert result["report_type"] == "annual"

    def test_year_defaults_to_current_when_missing(self):
        result = DocumentClassifier.classify_by_filename("000001_年度报告.docx")
        assert result["year"] == str(__import__("datetime").datetime.now().year)
        assert result["report_type"] == "annual"

    def test_priority_annual_over_quarterly(self):
        """多关键词同时出现时，年度报告优先级高于季度报告"""
        result = DocumentClassifier.classify_by_filename("000001_2025年年度报告及季度报告.pdf")
        assert result["report_type"] == "annual"
        assert result["period_end"] == "2025-12-31"

    def test_priority_semi_over_quarterly(self):
        """多关键词同时出现时，中期报告优先级高于季度报告"""
        result = DocumentClassifier.classify_by_filename("000001_2025年中期报告季度报告.pdf")
        assert result["report_type"] == "semi"
        assert result["period_end"] == "2025-06-30"

    def test_no_keyword_returns_empty(self):
        assert DocumentClassifier.classify_by_filename("random_file.txt") == {}
        assert DocumentClassifier.classify_by_filename("some_report_2025.pdf") == {}

    def test_resolve_report_type_by_keyword_priority(self):
        assert _resolve_report_type_by_keyword("年度报告")[0] == "annual"
        assert _resolve_report_type_by_keyword("中期报告")[0] == "semi"
        assert _resolve_report_type_by_keyword("季度报告")[0] == "q1"
        assert _resolve_report_type_by_keyword("二季度报告")[0] == "q2"
        assert _resolve_report_type_by_keyword("年度报告及季度报告")[0] == "annual"

    def test_extract_fund_code(self):
        assert _extract_fund_code("华夏成长000001年度报告.pdf") == "000001"
        assert _extract_fund_code("12345678_年报.pdf") == "12345678"
        assert _extract_fund_code("年报.pdf") is None

    def test_extract_year(self):
        assert _extract_year("2025年年报.pdf") == "2025"
        assert _extract_year("年报.pdf") == str(__import__("datetime").datetime.now().year)

    def test_strict_regex_still_works(self):
        """旧严格命名格式继续兼容"""
        result = DocumentClassifier.classify_by_filename("040008_annual_2025.pdf")
        assert result["fund_code"] == "040008"
        assert result["report_type"] == "annual"
        assert result["period_end"] == "2025-12-31"
