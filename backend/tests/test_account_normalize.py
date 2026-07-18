"""normalize_key / parse_numeric 与源 app_web_v4.py 行为对齐的回归测试。"""
from fund_extractor.account.normalize import normalize_key, parse_numeric


def test_normalize_key_fullwidth_to_halfwidth():
    assert normalize_key("账务＿资产（期末）．数") == "账务＿资产(期末).数"


def test_normalize_key_chinese_punctuation():
    # 数字+顿号→数字.；中文标点后空格去掉；全角冒号→半角
    assert normalize_key("1、 交易") == "1.交易"
    assert normalize_key("买卖—— 差价") == "买卖——差价"
    assert normalize_key("1. 交易") == "1.交易"
    # 中文数字不触发顿号转换，仅去标点后空格、全角转半角
    assert normalize_key("一、 交易性金融资产： 100") == "一、交易性金融资产:100"


def test_normalize_key_whitespace_and_quotes():
    assert normalize_key("  a\nb\rc  ") == "a b c"
    assert normalize_key("“收益”") == '"收益"'
    assert normalize_key("‘收益’") == "'收益'"


def test_parse_numeric_basic():
    assert parse_numeric(None) == ""
    assert parse_numeric("-") == 0
    assert parse_numeric("1,234.56") == 1234.56
    assert parse_numeric("1，234.5") == 1234.5


def test_parse_numeric_percent_and_units():
    assert parse_numeric("50%") == 0.5
    assert parse_numeric("100元") == 100
    # 源实现 re.sub(r'[份元万元]+$', '', ...) 只去尾部单位字符，不做万换算
    assert parse_numeric("3.5万份") == 3.5
    assert parse_numeric("abc") == "abc"
