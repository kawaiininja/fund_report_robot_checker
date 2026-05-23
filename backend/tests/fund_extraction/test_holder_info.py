from fund_extraction.extractors.holder_info import parse_data_row, try_extract_from_table


def test_parse_data_row_format_a():
    cells = ["32,863", "5,335.81", "16,189,614.92", "9.23", "159,161,080.94", "90.77"]
    parsed = parse_data_row(cells)
    assert parsed["holder_count"] == "32863"
    assert parsed["institution_ratio"] == "9.23"


def test_parse_data_row_format_b_total():
    cells = ["合计", "310,211", "4,806.90", "90,121,878.11", "6.04", "1,401,029,889.27", "93.96"]
    parsed = parse_data_row(cells)
    assert parsed["holder_count"] == "310211"


def test_try_extract_prefers_total_row():
    from docx import Document
    from docx.shared import Inches

    doc = Document()
    table = doc.add_table(rows=3, cols=7)
    table.rows[0].cells[0].text = "份额级别"
    table.rows[1].cells[0].text = "华安策略优选混合A"
    table.rows[1].cells[1].text = "309,900"
    table.rows[2].cells[0].text = "合计"
    table.rows[2].cells[1].text = "310,211"
    table.rows[2].cells[2].text = "4,806.90"
    table.rows[2].cells[3].text = "90,121,878.11"
    table.rows[2].cells[4].text = "6.04"
    table.rows[2].cells[5].text = "1,401,029,889.27"
    table.rows[2].cells[6].text = "93.96"

    parsed = try_extract_from_table(table)
    assert parsed is not None
    assert parsed["holder_count"] == "310211"
