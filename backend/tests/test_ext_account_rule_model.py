"""ExtAccountRule 模型建表与往返读写测试（SQLite metadata）。"""
from app.models.models import ExtAccountRule


def test_ext_account_rule_roundtrip(db):
    row = ExtAccountRule(
        file_keyword="资产负债表;合并",
        sheet_keyword="资产负债",
        table_name="资产负债表",
        header_rows=1,
        project_col="A",
        data_start_col="B",
        col_count="X",
        col_names=["期末数", "期初数"],
        share_handling="无",
        fund_code_source="文件名",
        fund_code_regex=r"(\d{6})",
        annual_table="3.1 资产负债表",
        mid_table="",
        quarter_table="",
        extract_mode="逐行",
    )
    db.add(row)
    db.commit()
    fetched = db.query(ExtAccountRule).filter_by(table_name="资产负债表").one()
    assert fetched.file_keyword == "资产负债表;合并"
    assert fetched.col_names == ["期末数", "期初数"]
    assert fetched.header_rows == 1
