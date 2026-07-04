"""P1-1 回归测试：验证'表格命名规则（关键词）'sheet 被正确消费。

验证目标（与修复预期严格对应）：
1. TableNamingRules 能从合并后的单 sheet 加载年报/中报/季报三组关键词规则。
2. 关键词按 & 分隔正确解析。
3. match() 方法根据表格文本返回匹配的标准表名。
4. 多份额变体（表格名称1~6）全部解析。
5. 不匹配时返回空列表。
6. ExtractionRules.load() 同时加载 naming_rules。
"""
import pytest
import openpyxl
from pathlib import Path

from app.services.ufa.config.extraction_rules import TableNamingRules, ExtractionRules
from app.services.ufa.config.models import ReportType, NamingRule


NAMING_HEADERS = [
    "报告类型", "表格内容关键词",
    "表格名称1", "表格名称2", "表格名称3", "表格名称4", "表格名称5", "表格名称6",
]


def _make_naming_rules_workbook(path: Path) -> None:
    """生成含合并关键词 sheet + 要素 sheet 的完整表格提取规则表。"""
    wb = openpyxl.Workbook()

    # 合并后的关键词 sheet（年报+中报+季报在同一个 sheet）
    ws1 = wb.active
    ws1.title = "表格命名规则（关键词）"
    ws1.append(NAMING_HEADERS)
    # 年报规则
    ws1.append([
        "年报",
        "基金名称&基金简称&基金主代码&基金运作方式&基金合同生效日",
        "2.1 基金基本情况", None, None, None, None, None,
    ])
    ws1.append([
        "年报",
        "过去三个月&过去六个月",
        "3.2.1 基金份额净值增长率及同期业绩比较基准（份额一）",
        "3.2.1 基金份额净值增长率及同期业绩比较基准（份额二）",
        "3.2.1 基金份额净值增长率及同期业绩比较基准（份额三）",
        None, None, None,
    ])
    ws1.append([
        "年报",
        "资 产：&货币资金&负 债：&资产总计",
        "7.1 资产负债表", None, None, None, None, None,
    ])
    # 中报规则
    ws1.append([
        "中报",
        "基金简称&基金管理人&基金托管人",
        "2.1 基金基本情况", None, None, None, None, None,
    ])
    # 季报规则
    ws1.append([
        "季报",
        "基金简称&基金主代码",
        "2 基金产品概况", None, None, None, None, None,
    ])

    # 合并后的要素提取规则 sheet（年报+中报+季报+审计报告在同一个 sheet）
    EXTRACTION_HEADERS = [
        "报告类型", "表格名称", "表格总列数", "项目所在列", "数据起始列", "项目起始行",
        "列名1", "列名2",
    ]
    ws2 = wb.create_sheet("表格要素提取规则")
    ws2.append(EXTRACTION_HEADERS)
    ws2.append(["年报", "2.1 基金基本情况", "X", "A", "B", 1, "（份额一）", "（份额二）"])
    ws2.append(["中报", "2.1 基金基本情况", "X", "A", "B", 1, "（份额一）", None])
    ws2.append(["季报", "2 基金产品概况", "X", "A", "B", 1, "（份额一）", None])
    ws2.append(["审计报告", "7.1 资产负债表", 4, "A", "B", 2, "附注号", "本年度"])

    # 3.1 专项 sheet
    ws7 = wb.create_sheet("3.1 主要会计数据和财务指标提取规则")
    ws7.append(["表格名称", "2.1 基金基本情况列数", "项目所在列", "数据起始列", "项目起始行", "列名1", "列名2", "列名3"])
    ws7.append(["3.1 主要会计数据和财务指标", 2, "A", "B", 3, "本年度（份额一）", "上年度（份额一）", "前年度（份额一）"])

    wb.save(path)


class TestTableNamingRules:
    """TableNamingRules 关键词加载与匹配。"""

    def test_loads_all_report_types(self, tmp_path):
        xlsx = tmp_path / "表格提取规则表.xlsx"
        _make_naming_rules_workbook(xlsx)

        naming = TableNamingRules(tmp_path)
        naming.load()

        assert len(naming.get_rules(ReportType.ANNUAL)) == 3
        assert len(naming.get_rules(ReportType.SEMI_ANNUAL)) == 1
        assert len(naming.get_rules(ReportType.QUARTERLY)) == 1

    def test_keywords_parsed_by_ampersand(self, tmp_path):
        xlsx = tmp_path / "表格提取规则表.xlsx"
        _make_naming_rules_workbook(xlsx)

        naming = TableNamingRules(tmp_path)
        naming.load()

        annual_rules = naming.get_rules(ReportType.ANNUAL)
        rule0 = annual_rules[0]
        assert "基金名称" in rule0.keywords
        assert "基金简称" in rule0.keywords
        assert "基金主代码" in rule0.keywords
        assert "基金运作方式" in rule0.keywords
        assert "基金合同生效日" in rule0.keywords
        assert len(rule0.keywords) == 5

    def test_match_returns_table_names(self, tmp_path):
        xlsx = tmp_path / "表格提取规则表.xlsx"
        _make_naming_rules_workbook(xlsx)

        naming = TableNamingRules(tmp_path)
        naming.load()

        # 模拟包含基金基本情况的表格文本（需含全部关键词）
        table_text = "基金名称 华安策略优选混合 基金简称 华安策略 基金主代码 040008 基金运作方式 契约型开放式 基金合同生效日 2010-01-01"
        matched = naming.match(ReportType.ANNUAL, table_text)
        assert "2.1 基金基本情况" in matched

    def test_match_multi_share_variants(self, tmp_path):
        xlsx = tmp_path / "表格提取规则表.xlsx"
        _make_naming_rules_workbook(xlsx)

        naming = TableNamingRules(tmp_path)
        naming.load()

        # 模拟净值表现表文本
        table_text = "过去三个月 1.23% 过去六个月 2.34% 过去一年 3.45%"
        matched = naming.match(ReportType.ANNUAL, table_text)
        assert len(matched) >= 3, f"应匹配3个份额变体，实际 {len(matched)}: {matched}"
        assert any("份额一" in name for name in matched)
        assert any("份额二" in name for name in matched)
        assert any("份额三" in name for name in matched)

    def test_match_no_match_returns_empty(self, tmp_path):
        xlsx = tmp_path / "表格提取规则表.xlsx"
        _make_naming_rules_workbook(xlsx)

        naming = TableNamingRules(tmp_path)
        naming.load()

        matched = naming.match(ReportType.ANNUAL, "这是一段不含任何关键词的文本")
        assert matched == []

    def test_match_empty_text_returns_empty(self, tmp_path):
        xlsx = tmp_path / "表格提取规则表.xlsx"
        _make_naming_rules_workbook(xlsx)

        naming = TableNamingRules(tmp_path)
        naming.load()

        assert naming.match(ReportType.ANNUAL, "") == []

    def test_missing_workbook_no_crash(self, tmp_path):
        naming = TableNamingRules(tmp_path)
        naming.load()
        assert naming.total_rules == 0
        assert naming.get_rules(ReportType.ANNUAL) == []


class TestExtractionRulesIntegration:
    """ExtractionRules.load() 同时加载 naming_rules。"""

    def test_naming_rules_loaded_with_extraction_rules(self, tmp_path):
        xlsx = tmp_path / "表格提取规则表.xlsx"
        _make_naming_rules_workbook(xlsx)

        rules = ExtractionRules(tmp_path)
        rules.load()

        assert rules.naming_rules is not None
        assert rules.naming_rules.total_rules > 0, "naming_rules 应已加载规则"

        # 验证可通过 naming_rules 做匹配
        matched = rules.naming_rules.match(
            ReportType.ANNUAL,
            "基金名称 测试基金 基金简称 简称 基金主代码 000001 基金运作方式 开放式 基金合同生效日 2020-01-01"
        )
        assert "2.1 基金基本情况" in matched

    def test_extraction_rules_still_work(self, tmp_path):
        """原有要素提取规则不受影响。"""
        xlsx = tmp_path / "表格提取规则表.xlsx"
        _make_naming_rules_workbook(xlsx)

        rules = ExtractionRules(tmp_path)
        rules.load()

        assert rules.table_count > 0, "要素提取规则仍应正常加载"
        rule = rules.get_rule("年报", "2.1 基金基本情况")
        assert rule is not None
        assert rule.item_col == "A"
