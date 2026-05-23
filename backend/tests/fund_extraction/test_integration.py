"""端到端：生成最小 docx 并跑规则提取 + 导出。"""

from pathlib import Path

import pytest
from docx import Document

from fund_extraction.exporters import save_to_excel, save_to_sqlite
from fund_extraction.rule_extractor import FundDataRuleExtractor


@pytest.fixture
def sample_docx(tmp_path) -> Path:
    path = tmp_path / "华安基金" / "主动权益类" / "040001_annual_report.docx"
    path.parent.mkdir(parents=True)
    doc = Document()
    doc.add_paragraph("华安策略优选混合型证券投资基金2024年年度报告")
    doc.add_paragraph("截至 2024 年 12 月 31 日")

    t0 = doc.add_table(rows=2, cols=2)
    t0.rows[0].cells[0].text = "基金名称"
    t0.rows[0].cells[1].text = "华安策略优选混合型证券投资基金"
    t0.rows[1].cells[0].text = "基金主代码"
    t0.rows[1].cells[1].text = "040001"

    t_fin = doc.add_table(rows=3, cols=2)
    t_fin.rows[0].cells[0].text = "主要会计数据和财务指标"
    t_fin.rows[1].cells[0].text = "本期已实现收益"
    t_fin.rows[1].cells[1].text = "170,257,295.34"
    t_fin.rows[2].cells[0].text = "期末基金资产净值"
    t_fin.rows[2].cells[1].text = "4,942,890,965.74"

    t_share = doc.add_table(rows=3, cols=2)
    t_share.rows[0].cells[0].text = "基金份额的变动"
    t_share.rows[1].cells[0].text = "报告期期初基金份额总额"
    t_share.rows[1].cells[1].text = "412,345,678.90"
    t_share.rows[2].cells[0].text = "报告期期末基金份额总额"
    t_share.rows[2].cells[1].text = "437,036,035.81"

    t_exp = doc.add_table(rows=2, cols=3)
    t_exp.rows[0].cells[0].text = "项目"
    t_exp.rows[0].cells[1].text = "本期（2024年1月1日至12月31日）"
    t_exp.rows[1].cells[0].text = "当期发生的基金应支付的管理费"
    t_exp.rows[1].cells[1].text = "36,425,022.28"
    t_exp.rows[1].cells[2].text = "39,463,669.91"

    t_holder = doc.add_table(rows=2, cols=6)
    t_holder.rows[0].cells[0].text = "持有人户数（户）"
    t_holder.rows[0].cells[1].text = "户均持有的基金份额"
    t_holder.rows[1].cells[0].text = "32,863"
    t_holder.rows[1].cells[1].text = "5,335.81"
    t_holder.rows[1].cells[2].text = "16,189,614.92"
    t_holder.rows[1].cells[3].text = "9.23"
    t_holder.rows[1].cells[4].text = "159,161,080.94"
    t_holder.rows[1].cells[5].text = "90.77"

    doc.save(str(path))
    return path


def test_rule_extractor_e2e(sample_docx, tmp_path):
    root = sample_docx.parent.parent.parent
    results = FundDataRuleExtractor().extract_batch(root, limit=1)
    assert len(results) == 1
    doc = results[0]
    assert doc.basic_info is not None
    assert doc.basic_info.fund_code == "040001"
    assert doc.share_changes
    assert doc.fund_expenses
    assert doc.holder_info

    out = tmp_path / "out"
    save_to_sqlite([doc], out / "fund_data_v2.db")
    save_to_excel([doc], out / "fund_data_v2.xlsx")
    assert (out / "fund_data_v2.db").exists()
    assert (out / "fund_data_v2.xlsx").exists()
