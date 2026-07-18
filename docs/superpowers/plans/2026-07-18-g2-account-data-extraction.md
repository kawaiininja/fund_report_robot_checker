# G2 账务数据提取回填 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把源项目（`年报核对程序/app_web_v4.py`）的账务数据提取能力完整回填到目标项目（`数字员工`，FastAPI + `backend/src/fund_extractor`）：账务 Excel 上传 → 按《账务数据提取规则表》提取 `账务_*` 字段 → 持久化到 UFA 底稿 → 跑通"账务数据勾稽"核对。

**Architecture:** 提取核心移植为纯库模块 `fund_extractor/account/`（normalize / excel 工具 / 提取器三层，逐字对齐源逻辑保证 L3 一致）；规则表落成 DB 模型 `ext_account_rule` + 复用 `db_sheet_crud` 的 CRUD/导入导出路由；账务字段作为 `category="账务数据"` 的 `UFAFieldValue` 挂到报告最新提取运行上，勾稽复用现有 `ReconciliationEngine`，仅新增 scope 映射 `"accounting" → "账务数据勾稽"`，引擎零改动。

**Tech Stack:** Python 3.12 / FastAPI / SQLAlchemy 2.0（typed mappings）/ PostgreSQL（JSONB；测试跑 SQLite metadata）/ openpyxl / xlrd（新依赖）/ Vue 3 + TS 前端。

**源侧取材锚点（只读，勿改）:** `年报核对程序/app_web_v4.py`
- `load_account_rules` :545、`extract_account_data` :701、`_merge_balance_sheet_xls` :633、`_eval_excel_formula` :656
- `normalize_key` :186（依赖正则 :167-169）、`parse_numeric` :286
- 上传 `/upload_account` :3756；公式同步 `_build_acct_rule_key_mapping` :4248、`api_save_acct_rule` :5195

**目标侧复用锚点:**
- CRUD 模板：`backend/app/routers/extraction_rules.py`（本计划照其结构新建路由）
- SheetConfig：`backend/app/core/db_sheet_crud.py:22`
- 模型模板：`backend/app/models/models.py:1114`（`ExtElementRule`）
- 迁移模板：`backend/alembic/versions/c3d4e5f6a7b8_create_recon_audit_report_and_accounting_tables.py`
- 勾稽编排模板：`backend/app/services/channel_u_service.py:64-125`
- scope 映射：`backend/app/services/ufa/issue_presentation.py:20`（`RECON_SCOPE_SHEETS`）
- 测试 fixture：`backend/tests/conftest.py:125`（`client` = admin 角色 TestClient）；API 测试模板 `backend/tests/test_extraction_recon_rules_api.py`

## Global Constraints

- 所有路径相对于仓库根 `/Users/amonmiao/Downloads/年报核对程序/数字员工/`；后端命令均在 `backend/` 下执行。
- 新依赖：`xlrd>=2.0.1` 加入 `backend/requirements.txt`（.xls 读取；Task 1 完成）。
- key 生成必须与源程序逐字一致：`normalize_key` / `parse_numeric` 从 `app_web_v4.py:167-209,286-306` 移植，不得"改进"。
- 账务字段持久化固定 `category="账务数据"`，`ufa_address = label = key`。
- 规则 CRUD 全部走 `db_sheet_crud` 的 `SheetConfig` 模式；增删改/导入后必须调用 `notify_rules_changed`（G4 已有机制）。
- 测试命令：`cd backend && python -m pytest tests/<file> -v`；全量回归 `python -m pytest tests/ -x -q`。
- 提交信息遵循仓库 git log 风格（如 `feat(account): ...`），每个 Task 结束至少一次提交。

---

### Task 1: 库层工具 — normalize + excel 工具

**Files:**
- Create: `backend/src/fund_extractor/account/__init__.py`
- Create: `backend/src/fund_extractor/account/normalize.py`
- Create: `backend/src/fund_extractor/account/excel_utils.py`
- Modify: `backend/requirements.txt`（加 `xlrd>=2.0.1`）
- Test: `backend/tests/test_account_normalize.py`、`backend/tests/test_account_excel_utils.py`

**Interfaces:**
- Produces:
  - `normalize_key(key_str: str) -> str` — 与源 `app_web_v4.py:186` 逐字一致
  - `parse_numeric(value, precision: int = 4)` — 与源 :286 逐字一致
  - `merge_balance_sheet_rows(xlrd_wb) -> list[list]` — 资产负债表 .xls 左右栏拼接
  - `eval_excel_formula(formula: str, ws) -> float | None` — 简单公式求值（+ - * / 与单元格引用）
  - `open_account_workbook(file_path: str) -> tuple[openpyxl.Workbook, openpyxl.Workbook | None]` — 返回 (值模式 wb, 公式模式 wb|None)；.xls 经 xlrd 转 openpyxl（含资产负债表拼接），.xlsx 双加载

- [ ] **Step 1: 加依赖并写 `__init__.py`**

`backend/requirements.txt` 在 `openpyxl>=3.1.0` 后加一行：

```
xlrd>=2.0.1
```

`backend/src/fund_extractor/account/__init__.py`：

```python
"""账务数据提取 — 移植自源项目 app_web_v4.py 的 extract_account_data 体系。"""

from .rules import AccountRule  # noqa: F401
from .extractor import AccountExtractionResult, extract_account_data  # noqa: F401
```

运行 `cd backend && pip install xlrd>=2.0.1`（或 `pip install -r requirements.txt`）。

- [ ] **Step 2: 写失败测试 test_account_normalize.py**

```python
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
```

- [ ] **Step 3: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_account_normalize.py -v`
Expected: FAIL（`ModuleNotFoundError: fund_extractor.account.normalize`）

- [ ] **Step 4: 实现 normalize.py（逐字移植）**

```python
"""key 规范化与数值解析 — 逐字移植自源 app_web_v4.py:167-209, 286-306。

禁止"改进"：账务勾稽公式的字段名与提取 key 的匹配依赖与源完全一致的行为。
"""

import re

_RE_MULTI_SPACE = re.compile(r"\s+")
_RE_NUM_DUN = re.compile(r'(\d+)\s*、')
_RE_NUM_DOT_SPACE = re.compile(r'(\d+\.)\s+')


def normalize_key(key_str):
    s = str(key_str).strip().replace("\n", " ").replace("\r", " ")
    s = s.replace('．', '.')
    s = s.replace('。', '.')
    s = s.replace('（', '(')
    s = s.replace('）', ')')
    s = s.replace('，', ',')
    s = s.replace('‘', "'")
    s = s.replace('’', "'")
    s = s.replace('“', '"')
    s = s.replace('”', '"')
    s = s.replace('：', ':')
    s = s.replace('；', ';')
    s = s.replace('？', '?')
    s = s.replace('！', '!')
    s = s.replace('－', '——')
    s = _RE_NUM_DUN.sub(r'\1.', s)
    s = _RE_NUM_DOT_SPACE.sub(r'\1', s)
    s = re.sub(r'([——：:，,、；;！!？?])\s+', r'\1', s)
    return _RE_MULTI_SPACE.sub(" ", s)


def parse_numeric(value, precision=4):
    if value is None:
        return ""
    text = str(value).strip()
    if not text or text == '-':
        return 0
    text_clean = text.replace(',', '').replace('，', '')
    is_percent = False
    if text_clean.endswith('%'):
        is_percent = True
        text_clean = text_clean[:-1]
    text_clean = re.sub(r'[份元万元]+$', '', text_clean)
    try:
        num = float(text_clean)
        if is_percent:
            num = num / 100.0
        return round(num, precision)
    except (ValueError, TypeError):
        return text
```

同时先建空的 `rules.py` / `extractor.py` 占位（`__init__.py` 引用了它们）：每个文件先只放 docstring，Task 2 填实。

- [ ] **Step 5: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_account_normalize.py -v`
Expected: PASS

- [ ] **Step 6: 写失败测试 test_account_excel_utils.py**

```python
"""excel 工具：资产负债表拼接 / 公式求值 / 双模式打开。"""
import openpyxl
import pytest

from fund_extractor.account.excel_utils import (
    eval_excel_formula,
    merge_balance_sheet_rows,
    open_account_workbook,
)


class _FakeSheet:
    """duck-type xlrd sheet：ncols/nrows/cell_value。"""

    def __init__(self, rows):
        self._rows = rows
        self.ncols = max(len(r) for r in rows)
        self.nrows = len(rows)

    def cell_value(self, r, c):
        row = self._rows[r]
        return row[c] if c < len(row) else ""


class _FakeXlrdWb:
    def __init__(self, rows):
        self._sheet = _FakeSheet(rows)

    def sheet_by_index(self, i):
        return self._sheet


def _balance_rows():
    # 6 列布局：A/B/C 左栏，D/E/F 右栏；右栏从第 6 行（索引 5）开始拼到左栏下方
    rows = [["项目", "行次", "期末", "项目", "行次", "期末"]]  # row0 表头
    for i in range(1, 5):
        rows.append([f"左{i}", i, i * 10, "", "", ""])
    rows.append(["左5", 5, 50, "右5", 5, 55])
    rows.append(["左6", 6, 60, "右6", 6, 66])
    return rows


def test_merge_balance_sheet_rows_appends_right_column():
    merged = merge_balance_sheet_rows(_FakeXlrdWb(_balance_rows()))
    # 左栏 7 行 + 右栏非空 2 行（右5、右6）
    assert len(merged) == 9
    assert merged[0] == ["项目", "行次", "期末"]
    assert merged[5] == ["左5", 5, 50]
    assert merged[7] == ["右5", 5, 55]
    assert merged[8] == ["右6", 6, 66]
    # 右栏索引 1-4 为空，不追加
    assert all(r[0] != "" for r in merged)


def test_eval_excel_formula():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["C4"] = 10
    ws["C16"] = 4
    assert eval_excel_formula("=C4/C16*100", ws) == 25.0
    assert eval_excel_formula("=C4+C16", ws) == 14.0
    assert eval_excel_formula("=C4-C16", ws) == 6.0
    assert eval_excel_formula("=C4*C16", ws) == 40.0
    # 引用空单元格按 0 处理
    assert eval_excel_formula("=C4+Z99", ws) == 10.0
    # 无法解析返回 None
    assert eval_excel_formula("=SUM(C4:C16)", ws) is None


def test_open_account_workbook_xlsx(tmp_path):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "数据"
    ws["A1"] = "项目"
    ws["B2"] = 42
    p = tmp_path / "513900 测试_资产负债表.xls"  # 后缀 .xls 但内容是 xlsx 不行——用真 xlsx
    p = tmp_path / "513900 测试.xlsx"
    wb.save(p)
    wb_val, wb_formula = open_account_workbook(str(p))
    assert "数据" in wb_val.sheetnames
    assert wb_val["数据"]["B2"].value == 42
    assert wb_formula is not None
    wb_val.close()
    wb_formula.close()
```

- [ ] **Step 7: 运行确认失败**

Run: `cd backend && python -m pytest tests/test_account_excel_utils.py -v`
Expected: FAIL（`ModuleNotFoundError: fund_extractor.account.excel_utils`）

- [ ] **Step 8: 实现 excel_utils.py（移植源 :633-695 与打开逻辑 :751-786）**

```python
"""账务 Excel 读取工具 — 移植自源 app_web_v4.py。"""

from __future__ import annotations

import os
import re

import xlrd
from openpyxl import Workbook, load_workbook


def merge_balance_sheet_rows(xlrd_wb):
    """资产负债表.xls文件左右两栏拼接：D/E/F列从第6行（索引5）开始拼到A/B/C列下方"""
    ws = xlrd_wb.sheet_by_index(0)
    ncols = ws.ncols
    nrows = ws.nrows

    merged_rows = []
    for r in range(nrows):
        left_row = [ws.cell_value(r, c) if c < ncols else '' for c in range(3)]
        merged_rows.append(left_row)

    for r in range(5, nrows):
        right_row = [ws.cell_value(r, c + 3) if (c + 3) < ncols else '' for c in range(3)]
        if any(str(v).strip() for v in right_row):
            merged_rows.append(right_row)

    return merged_rows


import operator as _op

_EXCEL_OP_MAP = {'+': _op.add, '-': _op.sub, '*': _op.mul, '/': _op.truediv}


def eval_excel_formula(formula, ws):
    """计算简单Excel公式（支持 +、-、*、/ 和单元格引用，如 =C4/C16*100）"""
    expr = formula.lstrip('=').strip()
    tokens = re.split(r'([+\-*/])', expr)
    if len(tokens) < 2:
        return None
    try:
        def resolve_token(tok):
            tok = tok.strip()
            m = re.match(r'^([A-Z]+)(\d+)$', tok)
            if m:
                from openpyxl.utils import column_index_from_string
                col = column_index_from_string(m.group(1))
                row = int(m.group(2))
                val = ws.cell(row=row, column=col).value
                if val is None:
                    return 0
                if isinstance(val, str) and val.startswith('='):
                    return eval_excel_formula(val, ws) or 0
                return float(val)
            return float(tok)

        result = resolve_token(tokens[0])
        i = 1
        while i < len(tokens):
            op_str = tokens[i].strip()
            if op_str not in _EXCEL_OP_MAP:
                return None
            next_val = resolve_token(tokens[i + 1])
            result = _EXCEL_OP_MAP[op_str](result, next_val)
            i += 2
        return result
    except Exception:
        return None


def open_account_workbook(file_path):
    """打开账务 Excel，返回 (值模式 workbook, 公式模式 workbook|None)。

    - .xls：xlrd 读取后转 openpyxl；文件名含"资产负债表"时做左右栏拼接；
      无公式回退（返回的第二个值为 None）。
    - .xlsx：openpyxl 双加载（data_only=True / False），用于公式单元格回退。
    """
    basename = os.path.basename(file_path)
    is_balance_sheet = '资产负债表' in basename
    is_xls = file_path.lower().endswith('.xls') and not file_path.lower().endswith('.xlsx')

    if is_xls:
        xlrd_wb = xlrd.open_workbook(file_path)
        if is_balance_sheet:
            merged_rows = merge_balance_sheet_rows(xlrd_wb)
            wb = Workbook()
            wb.remove(wb.active)
            ws_new = wb.create_sheet(title='Sheet1')
            for row_data in merged_rows:
                ws_new.append(row_data)
        else:
            wb = Workbook()
            wb.remove(wb.active)
            for si in range(xlrd_wb.nsheets):
                xlrd_ws = xlrd_wb.sheet_by_index(si)
                ws_new = wb.create_sheet(title=xlrd_ws.name)
                for r in range(xlrd_ws.nrows):
                    row_data = [xlrd_ws.cell_value(r, c) for c in range(xlrd_ws.ncols)]
                    ws_new.append(row_data)
        return wb, None

    wb = load_workbook(file_path, read_only=True, data_only=True)
    try:
        wb_formula = load_workbook(file_path, read_only=True, data_only=False)
    except Exception:
        wb_formula = None
    return wb, wb_formula
```

- [ ] **Step 9: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_account_normalize.py tests/test_account_excel_utils.py -v`
Expected: 全部 PASS

- [ ] **Step 10: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/requirements.txt backend/src/fund_extractor/account/ backend/tests/test_account_normalize.py backend/tests/test_account_excel_utils.py
git commit -m "feat(account): 移植账务提取 normalize 与 excel 读取工具（含 xlrd 依赖）"
```

---

### Task 2: 库层核心 — AccountRule + 提取器

**Files:**
- Create: `backend/src/fund_extractor/account/rules.py`（Task 1 占位文件填实）
- Create: `backend/src/fund_extractor/account/extractor.py`（Task 1 占位文件填实）
- Test: `backend/tests/test_account_extractor.py`

**Interfaces:**
- Consumes: Task 1 的 `normalize_key`、`parse_numeric`、`open_account_workbook`、`eval_excel_formula`
- Produces:
  - `AccountRule` dataclass（字段名与源 `load_account_rules` 的 dict key 一致）
  - `AccountExtractionResult` dataclass：`data: dict[str, dict[str, Any]]`（fund_code → key→value）、`imported_tables: set[str]`、`errors: list[str]`
  - `extract_account_data(file_paths: list[str], rules: list[AccountRule]) -> AccountExtractionResult`
  - `strip_uuid_prefix(basename: str) -> str`

- [ ] **Step 1: 写失败测试（合成 xlsx，覆盖核心路径）**

```python
"""账务数据提取器测试 — 合成工作簿，期望值由源 app_web_v4.py extract_account_data 语义推导。"""
import openpyxl
import pytest

from fund_extractor.account.extractor import (
    AccountExtractionResult,
    extract_account_data,
    strip_uuid_prefix,
)
from fund_extractor.account.rules import AccountRule


def _make_xlsx(path, sheet_name, header, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = sheet_name
    ws.append(header)
    for r in rows:
        ws.append(r)
    wb.save(path)


def _row_rule(**kw):
    base = dict(
        file_keyword="资产负债表",
        sheet_keyword="Sheet",
        table_name="资产负债表",
        header_rows=1,
        project_col="A",
        data_start_col="B",
        col_count="X",
        col_names=["期末数", "期初数"],
        fund_code_source="文件名",
        fund_code_regex=r"(\d{6})",
        extract_mode="逐行",
    )
    base.update(kw)
    return AccountRule(**base)


def test_strip_uuid_prefix():
    assert strip_uuid_prefix("ffb64536-1111-2222-3333-444444444444_513900 xx.xls") == "513900 xx.xls"
    assert strip_uuid_prefix("513900 xx.xlsx") == "513900 xx.xlsx"


def test_extract_row_mode_basic(tmp_path):
    p = tmp_path / "513900 测试基金_资产负债表.xlsx"
    _make_xlsx(p, "Sheet1", ["项目", "期末数", "期初数"], [
        ["资产总计", 100.5, 90],
        ["负债合计", 40, 35],
    ])
    result = extract_account_data([str(p)], [_row_rule()])
    assert result.errors == []
    assert "513900" in result.data
    assert result.data["513900"]["账务_资产负债表_资产总计_期末数"] == 100.5
    assert result.data["513900"]["账务_资产负债表_资产总计_期初数"] == 90
    assert result.data["513900"]["账务_资产负债表_负债合计_期末数"] == 40
    assert "资产负债表" in result.imported_tables


def test_extract_uuid_prefixed_filename(tmp_path):
    p = tmp_path / "ffb64536-1111-2222-3333-444444444444_513900 测试基金_资产负债表.xlsx"
    _make_xlsx(p, "Sheet1", ["项目", "期末数", "期初数"], [["资产总计", 1, 2]])
    result = extract_account_data([str(p)], [_row_rule()])
    assert "513900" in result.data


def test_extract_summary_mode_with_divisor(tmp_path):
    p = tmp_path / "513900 测试基金_资产负债表.xlsx"
    _make_xlsx(p, "Sheet1", ["项目", "期末数", "期初数"], [
        ["A", 10, 20],
        ["B", 30, 40],
        ["C", "文本", None],
    ])
    rule = _row_rule(extract_mode="汇总/2")
    result = extract_account_data([str(p)], [rule])
    assert result.data["513900"]["账务_资产负债表_合计_期末数"] == 20.0   # (10+30)/2
    assert result.data["513900"]["账务_资产负债表_合计_期初数"] == 30.0   # (20+40)/2


def test_extract_duplicate_keys_get_suffix(tmp_path):
    p = tmp_path / "513900 测试基金_资产负债表.xlsx"
    # 两个同名 sheet 拼接 → 同 key 第二次出现加序号 2
    wb = openpyxl.Workbook()
    ws1 = wb.active
    ws1.title = "Sheet-1"
    ws1.append(["项目", "期末数", "期初数"])
    ws1.append(["资产总计", 1, 2])
    ws2 = wb.create_sheet("Sheet-2")
    ws2.append(["项目", "期末数", "期初数"])
    ws2.append(["资产总计", 3, 4])
    p = tmp_path / "513900 测试基金_资产负债表.xlsx"
    wb.save(p)
    result = extract_account_data([str(p)], [_row_rule()])
    assert result.data["513900"]["账务_资产负债表_资产总计_期末数"] == 1
    assert result.data["513900"]["账务_资产负债表_资产总计2_期末数"] == 3


def test_extract_fund_code_from_cell_content(tmp_path):
    p = tmp_path / "报表_资产负债表.xlsx"  # 文件名无基金代码
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["基金代码：513900 项目", "期末数", "期初数"])  # 前 5 行内容里找代码
    ws.append(["资产总计", 7, 8])
    p2 = tmp_path / "报表_资产负债表.xlsx"
    wb.save(p2)
    rule = _row_rule(fund_code_source="表格内容", header_rows=1)
    result = extract_account_data([str(p2)], [rule])
    assert "513900" in result.data
    assert result.data["513900"]["账务_资产负债表_资产总计_期末数"] == 7


def test_extract_no_matching_rule(tmp_path):
    p = tmp_path / "513900 利润表.xlsx"
    _make_xlsx(p, "Sheet1", ["项目", "数"], [["A", 1]])
    result = extract_account_data([str(p)], [_row_rule()])
    assert result.data == {}
    assert result.imported_tables == set()


def test_extract_keyword_priority_and_semicolon_and(tmp_path):
    p = tmp_path / "513900 资产负债表_合并.xlsx"
    _make_xlsx(p, "Sheet1", ["项目", "期末数", "期初数"], [["资产总计", 9, 9]])
    loose = _row_rule(file_keyword="资产负债表", table_name="宽松表")
    strict = _row_rule(file_keyword="资产负债表;合并", table_name="严格表")
    # 多关键词（AND）规则优先
    result = extract_account_data([str(p)], [loose, strict])
    assert "严格表" in result.imported_tables
    assert "宽松表" not in result.imported_tables
    assert result.data["513900"]["账务_严格表_资产总计_期末数"] == 9


def test_extract_formula_fallback(tmp_path):
    # data_only=True 时公式无缓存值 → 回退公式模式计算 =C2/C3*100
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["项目", "期末数", "比率"])
    ws.append(["A", 10, None])
    ws.append(["B", 4, None])
    ws["C2"] = "=B2/B3*100"
    # 删除缓存值：openpyxl 写公式后无缓存值，data_only 读取得 None —— 正好模拟
    p = tmp_path / "513900 测试基金_资产负债表.xlsx"
    wb.save(p)
    rule = _row_rule(col_names=["期末数", "比率"])
    result = extract_account_data([str(p)], [rule])
    assert result.data["513900"]["账务_资产负债表_A_比率"] == 250.0
```

- [ ] **Step 2: 运行确认失败**

Run: `cd backend && python -m pytest tests/test_account_extractor.py -v`
Expected: FAIL（import 失败）

- [ ] **Step 3: 实现 rules.py**

```python
"""账务数据提取规则 — 字段与源 load_account_rules 的 dict key 一一对应。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class AccountRule:
    file_keyword: str
    sheet_keyword: str = ""
    table_name: str = ""
    header_rows: int = 1
    project_col: str = "A"
    data_start_col: str = "B"
    col_count: str = "X"
    col_names: list[str] = field(default_factory=list)
    share_handling: str = "无"
    fund_code_source: str = "文件名"
    fund_code_regex: str = r"(\d{6})"
    annual_table: str = ""
    mid_table: str = ""
    quarter_table: str = ""
    extract_mode: str = "逐行"
```

- [ ] **Step 4: 实现 extractor.py（移植源 :701-963，返回结构化结果替代 sdata/print）**

```python
"""账务数据提取核心 — 移植自源 app_web_v4.py extract_account_data (:701)。

与源的行为差异（有意为之，仅限接口形态）：
- 入参为文件路径列表 + 规则列表，不再读写 session dict；
- 错误收集到 result.errors，不再 return 错误字符串 / print DEBUG；
- 输出为 AccountExtractionResult。
提取语义（关键词匹配、基金代码识别、逐行/汇总、序号去重）逐字对齐源。
"""

from __future__ import annotations

import logging
import os
import re
from dataclasses import dataclass, field
from typing import Any

from .excel_utils import eval_excel_formula, open_account_workbook
from .normalize import normalize_key, parse_numeric
from .rules import AccountRule

logger = logging.getLogger(__name__)

_UUID_PREFIX_RE = re.compile(
    r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}_'
)


@dataclass
class AccountExtractionResult:
    data: dict[str, dict[str, Any]] = field(default_factory=dict)
    imported_tables: set[str] = field(default_factory=set)
    errors: list[str] = field(default_factory=list)


def strip_uuid_prefix(basename: str) -> str:
    """去掉上传存储时加的 UUID 前缀（xxxxxxxx-...._原始文件名）。"""
    return _UUID_PREFIX_RE.sub('', basename)


def _match_file_keyword(keyword: str, name: str) -> bool:
    kws = [k.strip() for k in keyword.split(';') if k.strip()]
    return all(kw in name for kw in kws) if kws else False


def _keyword_count(keyword: str) -> int:
    return len([k.strip() for k in keyword.split(';') if k.strip()])


def extract_account_data(
    file_paths: list[str],
    rules: list[AccountRule],
) -> AccountExtractionResult:
    """遍历账务 Excel 文件，按规则提取 {fund_code: {key: value}}。"""
    result = AccountExtractionResult()
    if not rules:
        result.errors.append("未找到账务数据提取规则")
        return result

    account_data = result.data

    for file_path in file_paths:
        basename = os.path.basename(file_path)

        matched_rules = [r for r in rules if _match_file_keyword(r.file_keyword, basename)]
        matched_rules.sort(key=lambda r: _keyword_count(r.file_keyword), reverse=True)
        if matched_rules:
            matched_rules = [matched_rules[0]]
        if not matched_rules:
            logger.info("[account] 无匹配规则，跳过: %s", basename)
            continue

        for mr in matched_rules:
            result.imported_tables.add(mr.table_name)

        try:
            wb, wb_formula = open_account_workbook(file_path)
        except Exception as e:
            result.errors.append(f"无法打开文件{basename}: {e}")
            continue

        original_basename = strip_uuid_prefix(basename)

        file_level_fund_code = None
        for rule in matched_rules:
            if rule.fund_code_source == '文件名':
                try:
                    m = re.search(rule.fund_code_regex, original_basename)
                    if m:
                        file_level_fund_code = m.group(1)
                        break
                except re.error:
                    pass

        for rule in matched_rules:
            target_sheets = []
            sheet_kw_lower = rule.sheet_keyword.lower()
            for sn in wb.sheetnames:
                if sheet_kw_lower in sn.lower():
                    target_sheets.append(wb[sn])
            if not target_sheets:
                continue

            fund_code = file_level_fund_code
            if not fund_code and rule.fund_code_source == '表格内容':
                for target_sheet in target_sheets:
                    for row in target_sheet.iter_rows(min_row=1, max_row=5, values_only=True):
                        for cell_val in row:
                            if cell_val:
                                try:
                                    m = re.search(rule.fund_code_regex, str(cell_val))
                                    if m:
                                        fund_code = m.group(1)
                                        break
                                except re.error:
                                    pass
                        if fund_code:
                            break
                    if fund_code:
                        break

            if not fund_code:
                logger.info("[account] 跳过: 未识别基金代码 rule=%s file=%s", rule.table_name, basename)
                continue

            if fund_code not in account_data:
                account_data[fund_code] = {}

            for target_sheet in target_sheets:
                project_col_idx = ord(rule.project_col.upper()) - ord('A') + 1
                data_start_col_idx = ord(rule.data_start_col.upper()) - ord('A') + 1
                data_start_row = rule.header_rows + 1
                col_names = rule.col_names or []
                share_handling = rule.share_handling or '无'
                table_name = rule.table_name or ''
                extract_mode = rule.extract_mode or '逐行'

                actual_data_col_count = target_sheet.max_column - (data_start_col_idx - 1)
                if str(rule.col_count).upper() == 'X':
                    data_col_count = actual_data_col_count
                else:
                    try:
                        data_col_count = int(rule.col_count)
                    except (ValueError, TypeError):
                        data_col_count = actual_data_col_count

                if extract_mode.startswith('汇总'):
                    divisor = 1.0
                    if '/' in extract_mode:
                        parts = extract_mode.split('/')
                        if len(parts) == 2:
                            try:
                                divisor = float(parts[1])
                            except ValueError:
                                pass
                    all_rows = list(target_sheet.iter_rows(
                        min_row=data_start_row, max_row=target_sheet.max_row,
                        min_col=data_start_col_idx,
                        max_col=data_start_col_idx + data_col_count - 1,
                        values_only=True,
                    ))
                    for col_offset in range(data_col_count):
                        col_sum = 0.0
                        for row_data in all_rows:
                            if col_offset < len(row_data):
                                cell_value = row_data[col_offset]
                                if cell_value is not None and isinstance(cell_value, (int, float)):
                                    col_sum += float(cell_value)
                        if col_offset < len(col_names):
                            col_name = col_names[col_offset]
                        else:
                            col_name = f"列{col_offset + 1}"
                        key = normalize_key(f"账务_{table_name}_合计_{col_name}")
                        account_data[fund_code][key] = round(col_sum / divisor, 2) if divisor else round(col_sum, 2)
                    continue

                for row_idx in range(data_start_row, target_sheet.max_row + 1):
                    project_val = target_sheet.cell(row=row_idx, column=project_col_idx).value
                    if not project_val:
                        continue
                    project_name = str(project_val).strip()
                    if not project_name or project_name == '项目':
                        continue

                    numbered_name = project_name

                    for col_offset in range(data_col_count):
                        col_idx = data_start_col_idx + col_offset
                        cell_value = target_sheet.cell(row=row_idx, column=col_idx).value

                        if cell_value is None and wb_formula is not None:
                            formula_sheet_name = target_sheet.title
                            if formula_sheet_name in wb_formula.sheetnames:
                                formula_ws = wb_formula[formula_sheet_name]
                                fv = formula_ws.cell(row=row_idx, column=col_idx).value
                                if fv is not None:
                                    if isinstance(fv, str) and fv.startswith('='):
                                        calc_val = eval_excel_formula(fv, formula_ws)
                                        if calc_val is not None:
                                            cell_value = calc_val
                                    else:
                                        cell_value = fv

                        if col_offset < len(col_names):
                            col_name = col_names[col_offset]
                        else:
                            col_name = f"列{col_offset + 1}"

                        if share_handling == '份额名':
                            key = f"账务_{table_name}_{project_name}_{col_name}"
                        else:
                            key = f"账务_{table_name}_{numbered_name}_{col_name}"

                        key = normalize_key(key)
                        value = parse_numeric(cell_value) if cell_value is not None else 0

                        if key not in account_data[fund_code]:
                            account_data[fund_code][key] = value
                        else:
                            suffix = 2
                            while True:
                                if share_handling == '份额名':
                                    new_key = normalize_key(f"账务_{table_name}_{project_name}{suffix}_{col_name}")
                                else:
                                    new_key = normalize_key(f"账务_{table_name}_{numbered_name}{suffix}_{col_name}")
                                if new_key not in account_data[fund_code]:
                                    account_data[fund_code][new_key] = value
                                    break
                                suffix += 1

        wb.close()
        if wb_formula is not None:
            wb_formula.close()

    return result
```

注意：`.xls` 转出的 openpyxl workbook 不是 read_only 模式，`iter_rows`/`cell` 接口一致，无需分支处理。

- [ ] **Step 5: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_account_extractor.py -v`
Expected: 全部 PASS。若 `test_extract_formula_fallback` 失败，检查 openpyxl 保存后公式缓存行为（必要时在测试里改用 `wb_formula` 显式构造）；实现不得偏离源逻辑。

- [ ] **Step 6: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/src/fund_extractor/account/rules.py backend/src/fund_extractor/account/extractor.py backend/tests/test_account_extractor.py
git commit -m "feat(account): 移植账务数据提取核心（逐行/汇总/多基金/公式回退）"
```

---

### Task 3: 规则表模型 ExtAccountRule + alembic 迁移

**Files:**
- Modify: `backend/app/models/models.py`（在 `ExtRule31` 之后插入，约 :1174 后）
- Create: `backend/alembic/versions/<new>_create_ext_account_rule.py`
- Test: `backend/tests/test_ext_account_rule_model.py`

**Interfaces:**
- Produces: `ExtAccountRule` ORM 模型（表 `ext_account_rule`），供 Task 4 路由与 Task 6 服务 `from app.models.models import ExtAccountRule` 使用；列名与 Task 4 `SheetConfig.column_map` 的键一一对应。

- [ ] **Step 1: 写失败测试**

```python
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
```

- [ ] **Step 2: 运行确认失败**

Run: `cd backend && python -m pytest tests/test_ext_account_rule_model.py -v`
Expected: FAIL（ImportError）

- [ ] **Step 3: 在 models.py 的 ExtRule31 之后（:1174 后）插入模型**

```python
class ExtAccountRule(Base):
    """账务数据提取规则 — 来源 Excel《账务数据提取规则表.xlsx》单 sheet。"""
    __tablename__ = "ext_account_rule"

    id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), primary_key=True, default=uuid.uuid4
    )
    file_keyword: Mapped[str] = mapped_column(String(200), nullable=False, comment="文件名关键词，;分隔 AND")
    sheet_keyword: Mapped[str] = mapped_column(String(200), default="", server_default="")
    table_name: Mapped[str] = mapped_column(String(100), default="", server_default="")
    header_rows: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    project_col: Mapped[str] = mapped_column(String(5), default="A", server_default="A")
    data_start_col: Mapped[str] = mapped_column(String(5), default="B", server_default="B")
    col_count: Mapped[str] = mapped_column(String(10), default="X", server_default="X", comment="列数，X=动态")
    col_names: Mapped[dict | None] = mapped_column(JSONB, comment="列名数组 1~8")
    share_handling: Mapped[str] = mapped_column(String(20), default="无", server_default="无")
    fund_code_source: Mapped[str] = mapped_column(String(20), default="文件名", server_default="文件名")
    fund_code_regex: Mapped[str] = mapped_column(String(100), default=r"(\d{6})", server_default=r"(\d{6})")
    annual_table: Mapped[str] = mapped_column(String(100), default="", server_default="")
    mid_table: Mapped[str] = mapped_column(String(100), default="", server_default="")
    quarter_table: Mapped[str] = mapped_column(String(100), default="", server_default="")
    extract_mode: Mapped[str] = mapped_column(String(20), default="逐行", server_default="逐行", comment="逐行/汇总/汇总/N")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    def __repr__(self):
        return f"<ExtAccountRule {self.file_keyword} -> {self.table_name}>"
```

- [ ] **Step 4: 生成并检查 alembic 迁移**

```bash
cd backend
alembic revision -m "create ext_account_rule table"
```

编辑生成的文件，upgrade/downgrade 如下（列与模型逐一对应，参照迁移模板 `c3d4e5f6a7b8` 的写法）：

```python
def upgrade() -> None:
    op.create_table('ext_account_rule',
        sa.Column('id', postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column('file_keyword', sa.String(length=200), nullable=False),
        sa.Column('sheet_keyword', sa.String(length=200), server_default='', nullable=False),
        sa.Column('table_name', sa.String(length=100), server_default='', nullable=False),
        sa.Column('header_rows', sa.Integer(), server_default='1', nullable=False),
        sa.Column('project_col', sa.String(length=5), server_default='A', nullable=False),
        sa.Column('data_start_col', sa.String(length=5), server_default='B', nullable=False),
        sa.Column('col_count', sa.String(length=10), server_default='X', nullable=False),
        sa.Column('col_names', postgresql.JSONB(), nullable=True),
        sa.Column('share_handling', sa.String(length=20), server_default='无', nullable=False),
        sa.Column('fund_code_source', sa.String(length=20), server_default='文件名', nullable=False),
        sa.Column('fund_code_regex', sa.String(length=100), server_default=r'(\d{6})', nullable=False),
        sa.Column('annual_table', sa.String(length=100), server_default='', nullable=False),
        sa.Column('mid_table', sa.String(length=100), server_default='', nullable=False),
        sa.Column('quarter_table', sa.String(length=100), server_default='', nullable=False),
        sa.Column('extract_mode', sa.String(length=20), server_default='逐行', nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('ext_account_rule')
```

确认 `down_revision` 指向当前最新迁移头（`alembic heads` 查看）。

- [ ] **Step 5: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_ext_account_rule_model.py -v`
Expected: PASS（测试走 metadata 建表，不依赖迁移执行；迁移留待部署环境 `alembic upgrade head` 时生效）

- [ ] **Step 6: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/app/models/models.py backend/alembic/versions/ backend/tests/test_ext_account_rule_model.py
git commit -m "feat(account): 新增 ext_account_rule 账务数据提取规则表模型与迁移"
```

---

### Task 4: 规则表 CRUD 路由 /api/account-extraction-rules

**Files:**
- Create: `backend/app/routers/account_extraction_rules.py`
- Modify: `backend/app/main.py`（:168 后加注册）
- Test: `backend/tests/test_account_extraction_rules_api.py`

**Interfaces:**
- Consumes: Task 3 `ExtAccountRule`；`db_sheet_crud` 的 `SheetConfig/list_sheet_data/add_row/update_row/delete_row/export_sheet_to_bytes/import_rows_from_upload/list_sheet_names`；`notify_rules_changed`
- Produces: HTTP 接口（形状与 `/api/extraction-rules` 完全一致，前端 Task 8 按此对接）：
  - `GET /api/account-extraction-rules/sheets` → `{sheets, filename}`
  - `GET /api/account-extraction-rules?sheet=&page=&page_size=&search=` → 分页列表
  - `POST /api/account-extraction-rules/rows?sheet=` `{data}` → 新增
  - `PUT /api/account-extraction-rules/rows/{record_id}?sheet=` `{data}` → 更新（**内部调用 Task 5 的 `sync_accounting_formulas`**，返回 `synced_formulas` 计数）
  - `DELETE /api/account-extraction-rules/rows/{record_id}?sheet=` → 删除
  - `GET /api/account-extraction-rules/export?sheet=` → xlsx 下载
  - `POST /api/account-extraction-rules/import?sheet=`（multipart file）→ 追加导入
  - sheet 名固定 `"账务数据提取规则"`

- [ ] **Step 1: 写失败测试**

```python
"""账务数据提取规则表 CRUD / 导入导出 API 测试。"""

_SHEET = "账务数据提取规则"


def test_list_sheets(client):
    resp = client.get("/api/account-extraction-rules/sheets")
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["filename"] == "账务数据提取规则表.xlsx"
    assert any(s["name"] == _SHEET for s in data["sheets"])


def test_crud_roundtrip(client):
    row = {
        "文件名关键词": "资产负债表;合并",
        "Sheet名关键词": "资产负债",
        "表格名": "资产负债表",
        "标题行数": "1",
        "项目列": "A",
        "数据起始列": "B",
        "列数": "X",
        "列名1": "期末数",
        "列名2": "期初数",
        "份额处理": "无",
        "基金代码来源": "文件名",
        "基金代码正则": r"(\d{6})",
        "对应年报表格": "3.1 资产负债表",
        "提取方式": "逐行",
    }
    resp = client.post("/api/account-extraction-rules/rows", params={"sheet": _SHEET}, json={"data": row})
    assert resp.status_code == 200, resp.text
    record_id = resp.json()["row"]["id"]

    resp = client.get("/api/account-extraction-rules", params={"sheet": _SHEET})
    assert resp.status_code == 200
    items = resp.json()["items"]
    assert len(items) == 1
    assert items[0]["文件名关键词"] == "资产负债表;合并"
    assert items[0]["列名1"] == "期末数"
    assert items[0]["列名2"] == "期初数"

    resp = client.put(
        f"/api/account-extraction-rules/rows/{record_id}",
        params={"sheet": _SHEET},
        json={"data": {**row, "表格名": "资产负债表新"}},
    )
    assert resp.status_code == 200, resp.text
    assert "synced_formulas" in resp.json()

    resp = client.delete(f"/api/account-extraction-rules/rows/{record_id}", params={"sheet": _SHEET})
    assert resp.status_code == 200
    resp = client.get("/api/account-extraction-rules", params={"sheet": _SHEET})
    assert resp.json()["total"] == 0


def test_default_page_size_is_20(client):
    resp = client.get("/api/account-extraction-rules")
    assert resp.status_code == 200
    assert resp.json()["page_size"] == 20


def test_export_import_roundtrip(client):
    row = {"文件名关键词": "利润表", "表格名": "利润表", "列名1": "本期"}
    client.post("/api/account-extraction-rules/rows", params={"sheet": _SHEET}, json={"data": row})
    resp = client.get("/api/account-extraction-rules/export", params={"sheet": _SHEET})
    assert resp.status_code == 200
    assert resp.headers["content-type"].startswith("application/vnd.openxmlformats")

    resp = client.post(
        "/api/account-extraction-rules/import",
        params={"sheet": _SHEET},
        files={"file": ("账务数据提取规则表.xlsx", resp.content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert resp.status_code == 200, resp.text
    # 追加模式：原有 1 行 + 导入 1 行
    resp = client.get("/api/account-extraction-rules", params={"sheet": _SHEET})
    assert resp.json()["total"] == 2
```

- [ ] **Step 2: 运行确认失败**

Run: `cd backend && python -m pytest tests/test_account_extraction_rules_api.py -v`
Expected: FAIL（404）

- [ ] **Step 3: 实现路由 account_extraction_rules.py**

```python
"""账务数据提取规则表管理路由
- 数据源：DB（ext_account_rule 表，单 sheet "账务数据提取规则"）
- 形状与 extraction_rules.py 一致；更新行时同步勾稽公式（Task 5 sync_accounting_formulas）
"""

import logging
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.db_sheet_crud import (
    SheetConfig,
    list_sheet_data,
    add_row,
    update_row,
    delete_row,
    export_sheet_to_bytes,
    import_rows_from_upload,
    list_sheet_names,
)
from ..core.security import get_current_user, require_role
from ..services.ufa.rule_change import notify_rules_changed
from ..services.ufa.account_rule_sync import sync_accounting_formulas
from ..models.models import ExtAccountRule, User

router = APIRouter()
logger = logging.getLogger(__name__)

_FILENAME = "账务数据提取规则表.xlsx"

SHEET_CONFIGS: dict[str, SheetConfig] = {
    "账务数据提取规则": SheetConfig(
        model=ExtAccountRule,
        # col_names 显式声明在 column_map 中以控制列顺序（与 ext_naming_rule 同款先例）；
        # 直填由 expand_fields 逻辑接管。
        column_map={
            "file_keyword": "文件名关键词",
            "sheet_keyword": "Sheet名关键词",
            "table_name": "表格名",
            "header_rows": "标题行数",
            "project_col": "项目列",
            "data_start_col": "数据起始列",
            "col_count": "列数",
            "col_names": "列名",
            "share_handling": "份额处理",
            "fund_code_source": "基金代码来源",
            "fund_code_regex": "基金代码正则",
            "annual_table": "对应年报表格",
            "mid_table": "对应中报表格",
            "quarter_table": "对应季报表格",
            "extract_mode": "提取方式",
        },
        expand_fields={"col_names": "列名"},
        expand_max=8,
        search_columns=["file_keyword", "table_name"],
    ),
}


@router.get("/sheets")
def list_sheets(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    return {"sheets": list_sheet_names(db, SHEET_CONFIGS), "filename": _FILENAME}


@router.get("")
def list_account_rules(
    sheet: str = Query("", description="Sheet 名称（空则返回第一个 sheet）"),
    page: int = Query(1, ge=1),
    page_size: int = Query(20, ge=1, le=500),
    search: str = Query("", description="搜索关键词"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    if not sheet:
        sheet = next(iter(SHEET_CONFIGS))
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    result = list_sheet_data(db, config, page=page, page_size=page_size, search=search)
    result["sheet"] = sheet
    return result


@router.post("/rows")
def add_row_endpoint(
    sheet: str = Query(..., description="Sheet 名称"),
    payload: dict = ...,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    result = add_row(db, config, payload.get("data", payload))
    if not result.get("success"):
        raise HTTPException(status_code=400, detail=result.get("error", "新增失败"))
    result["rules_changed"] = notify_rules_changed(db, current_user.id, f"{sheet} 新增行")
    return result


@router.put("/rows/{record_id}")
def update_row_endpoint(
    sheet: str = Query(..., description="Sheet 名称"),
    record_id: str = ...,
    payload: dict = ...,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    old_record = db.query(ExtAccountRule).filter(ExtAccountRule.id == record_id).first()
    if old_record is None:
        raise HTTPException(status_code=404, detail="记录不存在")
    old_snapshot = {
        "table_name": old_record.table_name,
        "col_names": list(old_record.col_names or []),
    }
    new_data = payload.get("data", payload)
    result = update_row(db, config, record_id, new_data)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "记录不存在"))
    db.refresh(old_record)
    synced = sync_accounting_formulas(
        db,
        old_snapshot,
        {"table_name": old_record.table_name, "col_names": list(old_record.col_names or [])},
    )
    result["synced_formulas"] = synced
    result["rules_changed"] = notify_rules_changed(db, current_user.id, f"{sheet} 更新行 {record_id}")
    return result


@router.delete("/rows/{record_id}")
def delete_row_endpoint(
    sheet: str = Query(..., description="Sheet 名称"),
    record_id: str = ...,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    result = delete_row(db, config, record_id)
    if not result.get("success"):
        raise HTTPException(status_code=404, detail=result.get("error", "记录不存在"))
    result["rules_changed"] = notify_rules_changed(db, current_user.id, f"{sheet} 删除行 {record_id}")
    return result


@router.get("/export")
def export_sheet(
    sheet: str = Query(..., description="Sheet 名称"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    content = export_sheet_to_bytes(db, config)
    filename = f"{_FILENAME.replace('.xlsx', '')}_{sheet}.xlsx"
    return StreamingResponse(
        iter([content]),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(filename)}"},
    )


@router.post("/import")
async def import_rows(
    sheet: str = Query(..., description="Sheet 名称"),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "rule_admin")),
):
    config = SHEET_CONFIGS.get(sheet)
    if config is None:
        raise HTTPException(status_code=400, detail=f"Sheet 不存在: {sheet}")
    file_content = await file.read()
    result = import_rows_from_upload(db, config, file_content, file.filename or "")
    result["rules_changed"] = notify_rules_changed(db, current_user.id, f"{sheet} 导入 Excel")
    return result
```

- [ ] **Step 4: main.py 注册（:168 extraction-rules 行后插入）**

```python
app.include_router(account_extraction_rules.router, prefix="/api/account-extraction-rules", tags=["账务数据提取规则表"])
```

并在文件顶部 import 区加 `from .routers import account_extraction_rules`（并入现有 import 列表形式）。

- [ ] **Step 5: 先建 Task 5 的空实现使 import 通过**

`backend/app/services/ufa/account_rule_sync.py`：

```python
"""账务规则行变更 → 账务数据勾稽公式片段同步。"""

from sqlalchemy.orm import Session


def sync_accounting_formulas(db: Session, old_row: dict, new_row: dict) -> int:
    """占位实现，Task 5 填实。"""
    return 0
```

- [ ] **Step 6: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_account_extraction_rules_api.py -v`
Expected: 全部 PASS

- [ ] **Step 7: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/app/routers/account_extraction_rules.py backend/app/main.py backend/app/services/ufa/account_rule_sync.py backend/tests/test_account_extraction_rules_api.py
git commit -m "feat(account): 账务数据提取规则表 CRUD/导入导出路由"
```

---

### Task 5: 勾稽公式同步（规则行更新时）

**Files:**
- Modify: `backend/app/services/ufa/account_rule_sync.py`（填实 Task 4 占位）
- Test: `backend/tests/test_account_rule_sync.py`

**Interfaces:**
- Consumes: `app.models.models.ReconAccountingDataRule`（:1274）
- Produces: `sync_accounting_formulas(db: Session, old_row: dict, new_row: dict) -> int`
  - `old_row`/`new_row` 形状：`{"table_name": str, "col_names": list[str]}`
  - 语义移植自源 `_build_acct_rule_key_mapping`（:4248）：表格名变化 → 映射；列名同位置新旧均非空且不同 → 映射；在全部 `recon_accounting_data_rule.formula` 上做字符串替换，返回被修改的规则条数。

- [ ] **Step 1: 写失败测试**

```python
"""账务规则变更同步勾稽公式测试。"""
from app.models.models import ReconAccountingDataRule
from app.services.ufa.account_rule_sync import sync_accounting_formulas


def _rule(formula):
    return ReconAccountingDataRule(rule_no="ZW001", formula=formula)


def test_sync_table_name_change(db):
    db.add(_rule("账务_资产负债表_资产总计_期末数 = 年报_资产总计"))
    db.add(_rule("账务_利润表_净利润_本期 > 0"))
    db.commit()
    count = sync_accounting_formulas(
        db,
        {"table_name": "资产负债表", "col_names": ["期末数"]},
        {"table_name": "资产负债表新", "col_names": ["期末数"]},
    )
    assert count == 1
    formulas = {r.formula for r in db.query(ReconAccountingDataRule).all()}
    assert "账务_资产负债表新_资产总计_期末数 = 年报_资产总计" in formulas
    assert "账务_利润表_净利润_本期 > 0" in formulas


def test_sync_col_name_change(db):
    db.add(_rule("账务_资产负债表_资产总计_期末数 = 1"))
    db.commit()
    count = sync_accounting_formulas(
        db,
        {"table_name": "资产负债表", "col_names": ["期末数", "期初数"]},
        {"table_name": "资产负债表", "col_names": ["年末数", "期初数"]},
    )
    assert count == 1
    assert db.query(ReconAccountingDataRule).one().formula == "账务_资产负债表_资产总计_年末数 = 1"


def test_sync_no_change(db):
    db.add(_rule("账务_资产负债表_资产总计_期末数 = 1"))
    db.commit()
    count = sync_accounting_formulas(
        db,
        {"table_name": "资产负债表", "col_names": ["期末数"]},
        {"table_name": "资产负债表", "col_names": ["期末数"]},
    )
    assert count == 0


def test_sync_empty_new_value_no_mapping(db):
    # 新值为空不产生映射（对齐源：old 与 new 均非空才建映射）
    db.add(_rule("账务_资产负债表_资产总计_期末数 = 1"))
    db.commit()
    count = sync_accounting_formulas(
        db,
        {"table_name": "资产负债表", "col_names": ["期末数"]},
        {"table_name": "", "col_names": []},
    )
    assert count == 0
```

- [ ] **Step 2: 运行确认失败**

Run: `cd backend && python -m pytest tests/test_account_rule_sync.py -v`
Expected: FAIL（占位实现返回 0）

- [ ] **Step 3: 填实 account_rule_sync.py**

```python
"""账务规则行变更 → 账务数据勾稽公式片段同步。

移植自源 app_web_v4.py:_build_acct_rule_key_mapping (:4248) + api_save_acct_rule (:5195)
的联动语义：表格名/列名变化时，把旧片段替换为新片段，保持勾稽公式与提取 key 一致。
源侧是整表对比，目标侧 CRUD 为行级，故映射在行级新旧值上构建，语义等价。
"""

import logging

from sqlalchemy.orm import Session

from app.models.models import ReconAccountingDataRule

logger = logging.getLogger(__name__)


def build_key_mapping(old_row: dict, new_row: dict) -> dict[str, str]:
    """对比单条规则行新旧数据，生成 key 片段映射（表格名 + 列名）。"""
    mapping: dict[str, str] = {}
    old_tn = (old_row.get("table_name") or "").strip()
    new_tn = (new_row.get("table_name") or "").strip()
    if old_tn and new_tn and old_tn != new_tn:
        mapping[old_tn] = new_tn
    old_cols = old_row.get("col_names") or []
    new_cols = new_row.get("col_names") or []
    for old_cn, new_cn in zip(old_cols, new_cols):
        old_cn = (old_cn or "").strip()
        new_cn = (new_cn or "").strip()
        if old_cn and new_cn and old_cn != new_cn:
            mapping[old_cn] = new_cn
    return mapping


def sync_accounting_formulas(db: Session, old_row: dict, new_row: dict) -> int:
    """把映射应用到全部账务数据勾稽规则公式，返回被修改的规则条数。"""
    mapping = build_key_mapping(old_row, new_row)
    if not mapping:
        return 0
    count = 0
    rules = db.query(ReconAccountingDataRule).all()
    for rule in rules:
        new_formula = rule.formula
        for old, new in mapping.items():
            new_formula = new_formula.replace(old, new)
        if new_formula != rule.formula:
            rule.formula = new_formula
            count += 1
    if count:
        db.commit()
        logger.info("[account-rule-sync] 同步更新 %d 条账务勾稽公式, mapping=%s", count, mapping)
    return count
```

- [ ] **Step 4: 运行测试确认通过（含 Task 4 的 API 测试回归）**

Run: `cd backend && python -m pytest tests/test_account_rule_sync.py tests/test_account_extraction_rules_api.py -v`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/app/services/ufa/account_rule_sync.py backend/tests/test_account_rule_sync.py
git commit -m "feat(account): 账务规则行更新时同步账务勾稽公式片段"
```

---

### Task 6: 账务上传/查询/清空端点 + 持久化服务

**Files:**
- Create: `backend/app/services/ufa/account_service.py`
- Create: `backend/app/routers/account_data.py`
- Modify: `backend/app/main.py`（注册）
- Test: `backend/tests/test_account_data_api.py`

**Interfaces:**
- Consumes: Task 2 `extract_account_data/AccountRule`；Task 3 `ExtAccountRule`；`UFAExtractionRun/UFAFieldValue`（models.py:572,594）；`ensure_upload_root`（`app/core/file_safety.py`）
- Produces（Task 7 复用）:
  - `load_account_rules_from_db(db: Session) -> list[AccountRule]`
  - `persist_account_fields(db, report, extract_run, fund_data: dict[str, Any]) -> int` — replace 语义：先删该 report 全部 run 的 `category="账务数据"` 行，再插入；返回插入条数
  - `latest_extract_run(db, report_id) -> UFAExtractionRun | None`
  - HTTP：
    - `POST /api/reports/{report_id}/account-files`（multipart 多文件）→ `{success, stored_files, funds_matched, fields_persisted, imported_tables, skipped_fund_codes, errors, accounting_recon}`
    - `GET /api/reports/{report_id}/account-fields` → `{fields: [{key, raw_value, numeric_value}], count}`
    - `DELETE /api/reports/{report_id}/account-fields` → `{success, deleted}`

设计要点：
- 文件存 `ensure_upload_root() / "account" / f"{uuid4}_{原始文件名}"`（uuid4 带连字符，配合 `strip_uuid_prefix` 提取原文件名中的基金代码）。
- 提取后只持久化 `report.fund.code` 对应的 fund_data；其他基金代码计入 `skipped_fund_codes` 返回。
- 无最新 extract run 时返回 409（提示先完成年报 Word 提取）。
- `numeric_value` 仅当值为 int/float 时写入；`raw_value=str(value)`。
- 上传成功后调用 Task 7 的 `run_accounting_reconciliation`（Task 7 前先 import 占位返回 None，同 Task 4/5 的先后手）。

- [ ] **Step 1: 写失败测试**

```python
"""账务数据上传/查询/清空 API 测试。"""
import io
import uuid

import openpyxl

from app.models.models import (
    ExtAccountRule, Fund, Report, UFAExtractionRun, UFAFieldValue,
)


def _seed_report(db):
    fund = Fund(code="513900", name="测试基金", type="股票型")
    db.add(fund)
    db.flush()
    report = Report(
        fund_id=fund.id, report_type="annual", period_end=__import__("datetime").date(2025, 12, 31),
        version="初稿", file_url="/uploads/x.docx", status="待审核",
    )
    db.add(report)
    db.flush()
    run = UFAExtractionRun(
        report_id=report.id, fund_code="513900", report_type="年报",
        period="2025", source_file="x.docx", status="success",
    )
    db.add(run)
    db.commit()
    return fund, report, run


def _seed_rule(db):
    db.add(ExtAccountRule(
        file_keyword="资产负债表", sheet_keyword="Sheet", table_name="资产负债表",
        header_rows=1, project_col="A", data_start_col="B", col_count="X",
        col_names=["期末数", "期初数"], fund_code_source="文件名",
        fund_code_regex=r"(\d{6})", extract_mode="逐行",
    ))
    db.commit()


def _xlsx_bytes():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["项目", "期末数", "期初数"])
    ws.append(["资产总计", 100.5, 90])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_upload_extract_persist_query_clear(client, db):
    fund, report, run = _seed_report(db)
    _seed_rule(db)

    resp = client.post(
        f"/api/reports/{report.id}/account-files",
        files=[("files", ("513900 测试基金_资产负债表.xlsx", _xlsx_bytes(),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()
    assert data["success"] is True
    assert data["funds_matched"] == ["513900"]
    assert data["fields_persisted"] == 2
    assert "资产负债表" in data["imported_tables"]

    rows = db.query(UFAFieldValue).filter_by(run_id=run.id, category="账务数据").all()
    assert len(rows) == 2
    by_key = {r.ufa_address: r for r in rows}
    assert float(by_key["账务_资产负债表_资产总计_期末数"].numeric_value) == 100.5

    resp = client.get(f"/api/reports/{report.id}/account-fields")
    assert resp.status_code == 200
    assert resp.json()["count"] == 2

    resp = client.delete(f"/api/reports/{report.id}/account-fields")
    assert resp.status_code == 200
    assert resp.json()["deleted"] == 2
    assert db.query(UFAFieldValue).filter_by(run_id=run.id, category="账务数据").count() == 0


def test_upload_replace_semantics(client, db):
    fund, report, run = _seed_report(db)
    _seed_rule(db)
    for _ in range(2):
        resp = client.post(
            f"/api/reports/{report.id}/account-files",
            files=[("files", ("513900 测试基金_资产负债表.xlsx", _xlsx_bytes(),
                              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
        assert resp.status_code == 200
    # replace：不累积
    assert db.query(UFAFieldValue).filter_by(run_id=run.id, category="账务数据").count() == 2


def test_upload_without_extract_run_409(client, db):
    fund = Fund(code="513900", name="测试基金", type="股票型")
    db.add(fund)
    db.flush()
    report = Report(
        fund_id=fund.id, report_type="annual", period_end=__import__("datetime").date(2025, 12, 31),
        version="初稿", file_url="/uploads/x.docx", status="待审核",
    )
    db.add(report)
    db.commit()
    _seed_rule(db)
    resp = client.post(
        f"/api/reports/{report.id}/account-files",
        files=[("files", ("513900 测试基金_资产负债表.xlsx", _xlsx_bytes(),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
    )
    assert resp.status_code == 409


def test_upload_skips_other_fund_codes(client, db):
    fund, report, run = _seed_report(db)
    _seed_rule(db)
    resp = client.post(
        f"/api/reports/{report.id}/account-files",
        files=[("files", ("110022 其他基金_资产负债表.xlsx", _xlsx_bytes(),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["fields_persisted"] == 0
    assert "110022" in data["skipped_fund_codes"]
```

注意：Fund/Report 的必填字段以 `models.py:53,79` 实际定义为准，写测试时对照调整（如 Fund 还有其他 nullable=False 列需一并填）。

- [ ] **Step 2: 运行确认失败**

Run: `cd backend && python -m pytest tests/test_account_data_api.py -v`
Expected: FAIL（404）

- [ ] **Step 3: 实现 account_service.py**

```python
"""账务数据服务：规则加载、上传文件存储、提取结果持久化（replace 语义）。"""

from __future__ import annotations

import logging
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from app.core.file_safety import ensure_upload_root
from app.models.models import (
    ExtAccountRule, Report, UFAExtractionRun, UFAFieldValue,
)
from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path

ensure_fund_extractor_path()

from fund_extractor.account import AccountRule, extract_account_data  # noqa: E402

logger = logging.getLogger(__name__)

ACCOUNT_CATEGORY = "账务数据"


def load_account_rules_from_db(db: Session) -> list[AccountRule]:
    rows = db.query(ExtAccountRule).all()
    return [
        AccountRule(
            file_keyword=r.file_keyword,
            sheet_keyword=r.sheet_keyword or "",
            table_name=r.table_name or "",
            header_rows=r.header_rows or 1,
            project_col=(r.project_col or "A").upper(),
            data_start_col=(r.data_start_col or "B").upper(),
            col_count=r.col_count or "X",
            col_names=list(r.col_names or []),
            share_handling=r.share_handling or "无",
            fund_code_source=r.fund_code_source or "文件名",
            fund_code_regex=r.fund_code_regex or r"(\d{6})",
            annual_table=r.annual_table or "",
            mid_table=r.mid_table or "",
            quarter_table=r.quarter_table or "",
            extract_mode=r.extract_mode or "逐行",
        )
        for r in rows
    ]


def store_account_upload(filename: str, content: bytes) -> str:
    """存到 uploads/account/{uuid}_{原名}，返回路径。uuid 带连字符以配合 strip_uuid_prefix。"""
    account_dir = ensure_upload_root() / "account"
    account_dir.mkdir(parents=True, exist_ok=True)
    dest = account_dir / f"{uuid.uuid4()}_{Path(filename).name}"
    dest.write_bytes(content)
    return str(dest)


def latest_extract_run(db: Session, report_id) -> UFAExtractionRun | None:
    return (
        db.query(UFAExtractionRun)
        .filter(UFAExtractionRun.report_id == report_id)
        .order_by(UFAExtractionRun.created_at.desc())
        .first()
    )


def persist_account_fields(
    db: Session,
    report: Report,
    extract_run: UFAExtractionRun,
    fund_data: dict[str, Any],
) -> int:
    """把单基金的账务 key→value 持久化为 UFAFieldValue（replace 语义）。

    先删除该 report 所有 run 下的旧账务字段，再插入新值到指定 run。
    """
    run_ids = [
        r.id for r in db.query(UFAExtractionRun.id).filter(
            UFAExtractionRun.report_id == report.id
        ).all()
    ]
    if run_ids:
        db.query(UFAFieldValue).filter(
            UFAFieldValue.run_id.in_(run_ids),
            UFAFieldValue.category == ACCOUNT_CATEGORY,
        ).delete(synchronize_session=False)

    count = 0
    for key, value in fund_data.items():
        numeric = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
        db.add(UFAFieldValue(
            run_id=extract_run.id,
            report_id=report.id,
            category=ACCOUNT_CATEGORY,
            ufa_address=key,
            label=key,
            raw_value=str(value),
            numeric_value=numeric,
        ))
        count += 1
    db.commit()
    return count


def clear_account_fields(db: Session, report: Report) -> int:
    run_ids = [
        r.id for r in db.query(UFAExtractionRun.id).filter(
            UFAExtractionRun.report_id == report.id
        ).all()
    ]
    if not run_ids:
        return 0
    deleted = db.query(UFAFieldValue).filter(
        UFAFieldValue.run_id.in_(run_ids),
        UFAFieldValue.category == ACCOUNT_CATEGORY,
    ).delete(synchronize_session=False)
    db.commit()
    return deleted


def extract_and_persist(
    db: Session,
    report: Report,
    stored_paths: list[str],
) -> dict:
    """提取 → 过滤本基金 → 持久化 → 触发账务勾稽。返回上传响应 dict。"""
    from app.services.ufa.accounting_recon import run_accounting_reconciliation

    rules = load_account_rules_from_db(db)
    if not rules:
        return {"success": False, "message": "未配置账务数据提取规则", "errors": ["未配置账务数据提取规则"]}

    extract_run = latest_extract_run(db, report.id)
    if extract_run is None:
        return {"success": False, "message": "该报告尚未完成年报提取，请先执行提取", "errors": ["no_extract_run"]}

    result = extract_account_data(stored_paths, rules)

    fund_code = (report.fund.code if report.fund else "") or extract_run.fund_code or ""
    fund_data = result.data.get(fund_code, {})
    skipped = sorted(fc for fc in result.data if fc != fund_code)

    persisted = persist_account_fields(db, report, extract_run, fund_data)

    recon = run_accounting_reconciliation(db, report, extract_run)

    return {
        "success": True,
        "funds_matched": [fund_code] if fund_data else [],
        "fields_persisted": persisted,
        "imported_tables": sorted(result.imported_tables),
        "skipped_fund_codes": skipped,
        "errors": result.errors,
        "accounting_recon": recon,
    }
```

- [ ] **Step 4: 建 Task 7 占位 + 实现路由 account_data.py**

`backend/app/services/ufa/accounting_recon.py` 占位：

```python
"""账务数据勾稽编排（Task 7 填实）。"""


def run_accounting_reconciliation(db, report, extract_run):
    return None
```

`backend/app/routers/account_data.py`：

```python
"""账务数据上传 / 查询 / 清空路由。"""

import logging

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File
from sqlalchemy.orm import Session

from ..core.database import get_db
from ..core.security import get_current_user, require_role
from ..models.models import Report, UFAExtractionRun, UFAFieldValue, User
from ..services.ufa.account_service import (
    ACCOUNT_CATEGORY,
    clear_account_fields,
    extract_and_persist,
    latest_extract_run,
    store_account_upload,
)

router = APIRouter()
logger = logging.getLogger(__name__)

_ALLOWED_EXT = {"xls", "xlsx"}


@router.post("/reports/{report_id}/account-files")
async def upload_account_files(
    report_id: str,
    files: list[UploadFile] = File(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "auditor", "fund_accountant")),
):
    """上传账务系统 Excel（可多文件），提取并持久化账务字段，随后自动执行账务勾稽。"""
    report = db.query(Report).filter(Report.id == report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    if not files:
        raise HTTPException(status_code=400, detail="未选择文件")

    stored: list[str] = []
    for f in files:
        name = f.filename or ""
        ext = name.lower().rsplit(".", 1)[-1] if "." in name else ""
        if ext not in _ALLOWED_EXT:
            raise HTTPException(status_code=400, detail=f"仅支持 .xls/.xlsx 文件: {name}")
        stored.append(store_account_upload(name, await f.read()))

    if latest_extract_run(db, report.id) is None:
        raise HTTPException(status_code=409, detail="该报告尚未完成年报提取，请先执行提取")

    result = extract_and_persist(db, report, stored)
    if not result.get("success"):
        raise HTTPException(status_code=422, detail=result.get("message", "提取失败"))
    result["stored_files"] = len(stored)
    return result


@router.get("/reports/{report_id}/account-fields")
def list_account_fields(
    report_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    report = db.query(Report).filter(Report.id == report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    rows = (
        db.query(UFAFieldValue)
        .join(UFAExtractionRun, UFAFieldValue.run_id == UFAExtractionRun.id)
        .filter(UFAExtractionRun.report_id == report.id, UFAFieldValue.category == ACCOUNT_CATEGORY)
        .order_by(UFAFieldValue.created_at)
        .all()
    )
    return {
        "fields": [
            {"key": r.ufa_address, "raw_value": r.raw_value,
             "numeric_value": float(r.numeric_value) if r.numeric_value is not None else None}
            for r in rows
        ],
        "count": len(rows),
    }


@router.delete("/reports/{report_id}/account-fields")
def delete_account_fields(
    report_id: str,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_role("admin", "auditor", "fund_accountant")),
):
    report = db.query(Report).filter(Report.id == report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    deleted = clear_account_fields(db, report)
    return {"success": True, "deleted": deleted}
```

main.py 注册（Task 4 行后）：`app.include_router(account_data.router, prefix="/api", tags=["账务数据"])` + import。

- [ ] **Step 5: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_account_data_api.py -v`
Expected: 全部 PASS

- [ ] **Step 6: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/app/services/ufa/account_service.py backend/app/services/ufa/accounting_recon.py backend/app/routers/account_data.py backend/app/main.py backend/tests/test_account_data_api.py
git commit -m "feat(account): 账务 Excel 上传/提取/持久化与查询清空端点"
```

---

### Task 7: 账务勾稽打通（scope="accounting"）

**Files:**
- Modify: `backend/app/services/ufa/issue_presentation.py:20`（`RECON_SCOPE_SHEETS` 加映射）
- Modify: `backend/app/services/ufa/accounting_recon.py`（填实）
- Modify: `backend/app/services/channel_u_service.py`（Word 提取闭环后补跑账务勾稽，:114-125 区域）
- Test: `backend/tests/test_accounting_recon.py`

**Interfaces:**
- Consumes: `get_ufa_rules_manager().get_reconciliation_rules("accounting")`（经映射取"账务数据勾稽"sheet 规则，不含 builtin）；`ReconciliationEngine`（engine.py:114，`scope` 不在 `{"cross","all"}` 时按当期 store 评估——引擎零改动）；`PostgresDataLoader/PostgresReconciliationSink`
- Produces: `run_accounting_reconciliation(db, report, extract_run) -> dict | None`
  - 无账务字段或无规则 → None
  - 有 → 删除该 extract_run 旧的 scope="accounting" 运行（cascade 删结果），重跑并返回 `{"recon_run_id", "rules_total", "rules_passed", "rules_failed", "rules_skipped"}`

- [ ] **Step 1: 写失败测试**

```python
"""账务勾稽打通测试：账务字段 + 账务规则 → 生成 scope=accounting 的核对运行。"""
import io
import openpyxl

from app.models.models import (
    ExtAccountRule, Fund, ReconAccountingDataRule, Report,
    UFAExtractionRun, UFAFieldValue, UFAReconciliationRun,
)


def _seed(db, formula):
    fund = Fund(code="513900", name="测试基金", type="股票型")
    db.add(fund)
    db.flush()
    report = Report(
        fund_id=fund.id, report_type="annual", period_end=__import__("datetime").date(2025, 12, 31),
        version="初稿", file_url="/uploads/x.docx", status="待审核",
    )
    db.add(report)
    db.flush()
    run = UFAExtractionRun(
        report_id=report.id, fund_code="513900", report_type="年报",
        period="2025", source_file="x.docx", status="success",
    )
    db.add(run)
    db.flush()
    # 年报侧字段：与账务字段配对的等值字段
    db.add(UFAFieldValue(
        run_id=run.id, report_id=report.id, category="年报",
        ufa_address="资产总计_期末数", label="资产总计_期末数",
        raw_value="100.5", numeric_value=100.5,
    ))
    db.add(ExtAccountRule(
        file_keyword="资产负债表", sheet_keyword="Sheet", table_name="资产负债表",
        col_names=["期末数", "期初数"], fund_code_source="文件名", fund_code_regex=r"(\d{6})",
    ))
    db.add(ReconAccountingDataRule(rule_no="ZW001", formula=formula))
    db.commit()
    return fund, report, run


def _xlsx_bytes():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Sheet1"
    ws.append(["项目", "期末数", "期初数"])
    ws.append(["资产总计", 100.5, 90])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_accounting_recon_pass(client, db):
    fund, report, run = _seed(db, "账务_资产负债表_资产总计_期末数 = 资产总计_期末数")
    resp = client.post(
        f"/api/reports/{report.id}/account-files",
        files=[("files", ("513900 测试基金_资产负债表.xlsx", _xlsx_bytes(),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
    )
    assert resp.status_code == 200, resp.text
    recon = resp.json()["accounting_recon"]
    assert recon is not None
    assert recon["rules_total"] == 1
    assert recon["rules_passed"] == 1

    runs = db.query(UFAReconciliationRun).filter_by(extract_run_id=run.id, scope="accounting").all()
    assert len(runs) == 1


def test_accounting_recon_fail_on_mismatch(client, db):
    fund, report, run = _seed(db, "账务_资产负债表_资产总计_期末数 = 资产总计_期末数")
    # 改年报字段值制造不一致
    row = db.query(UFAFieldValue).filter_by(ufa_address="资产总计_期末数").one()
    row.numeric_value = 999
    db.commit()
    resp = client.post(
        f"/api/reports/{report.id}/account-files",
        files=[("files", ("513900 测试基金_资产负债表.xlsx", _xlsx_bytes(),
                          "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
    )
    recon = resp.json()["accounting_recon"]
    assert recon["rules_failed"] == 1


def test_accounting_recon_rerun_replaces(client, db):
    fund, report, run = _seed(db, "账务_资产负债表_资产总计_期末数 = 资产总计_期末数")
    for _ in range(2):
        client.post(
            f"/api/reports/{report.id}/account-files",
            files=[("files", ("513900 测试基金_资产负债表.xlsx", _xlsx_bytes(),
                              "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"))],
        )
    runs = db.query(UFAReconciliationRun).filter_by(extract_run_id=run.id, scope="accounting").all()
    assert len(runs) == 1
```

注意：公式语法（`A = B` 形式、字段名 token）以 `fund_extractor.reconciliation` 解析器实际支持的为准——写测试前先跑一条当期规则的最小用例确认公式格式；若语义层要求特定比较符/结构，按 `tests/test_formula_parser_field_parens.py` 中已有公式样例调整。rules_manager 单例缓存 snapshot：`_seed` 提交规则行后必须调用 `get_ufa_rules_manager().reload()`（rules_manager.py:103，公开方法）让新规则生效。

- [ ] **Step 2: 运行确认失败**

Run: `cd backend && python -m pytest tests/test_accounting_recon.py -v`
Expected: FAIL（`accounting_recon` 为 None / 无 accounting run）

- [ ] **Step 3: 加 scope 映射**

`issue_presentation.py:20`：

```python
RECON_SCOPE_SHEETS = {
    "current": "当期勾稽",
    "cross": "跨期勾稽",
    "accounting": "账务数据勾稽",
}
```

- [ ] **Step 4: 填实 accounting_recon.py**

```python
"""账务数据勾稽编排：scope="accounting"，引擎按当期 store 评估（含账务字段）。"""

from __future__ import annotations

import logging
from decimal import Decimal, InvalidOperation

from sqlalchemy.orm import Session

from app.models.models import (
    Report, SystemConfig, UFAExtractionRun, UFAFieldValue, UFAReconciliationRun,
)
from app.services.ufa.account_service import ACCOUNT_CATEGORY
from app.services.ufa.fund_extractor_bridge import ensure_fund_extractor_path

ensure_fund_extractor_path()

from app.services.ufa.pg_data_loader import PostgresDataLoader  # noqa: E402
from app.services.ufa.pg_sink import PostgresReconciliationSink  # noqa: E402
from app.services.ufa.rules_manager import get_ufa_rules_manager  # noqa: E402
from fund_extractor.reconciliation.engine import ReconciliationEngine  # noqa: E402

logger = logging.getLogger(__name__)


def _is_new_fund(fund, report) -> bool:
    if fund is None or fund.established_date is None or report.period_end is None:
        return False
    return (report.period_end - fund.established_date).days < 365


def run_accounting_reconciliation(db: Session, report: Report, extract_run: UFAExtractionRun) -> dict | None:
    """对该 extract_run 执行账务数据勾稽（replace 语义：先删旧 accounting 运行）。"""
    has_fields = db.query(UFAFieldValue).filter_by(
        run_id=extract_run.id, category=ACCOUNT_CATEGORY,
    ).count() > 0
    if not has_fields:
        return None

    rules_manager = get_ufa_rules_manager()
    rules = rules_manager.get_reconciliation_rules("accounting")
    if not rules:
        logger.info("[accounting-recon] 无账务数据勾稽规则，跳过")
        return None

    old_runs = db.query(UFAReconciliationRun).filter_by(
        extract_run_id=extract_run.id, scope="accounting",
    ).all()
    for old in old_runs:
        db.delete(old)
    db.flush()

    fund = report.fund
    fund_type = (fund.type or "") if fund else ""
    tolerance_val = Decimal("0.01")
    tolerance_config = db.query(SystemConfig).filter_by(key="ufa_reconciliation_tolerance").first()
    if tolerance_config:
        try:
            tolerance_val = Decimal(tolerance_config.value)
        except InvalidOperation:
            logger.warning("Invalid tolerance %s, fallback 0.01", tolerance_config.value)

    engine = ReconciliationEngine(
        data_loader=PostgresDataLoader(db),
        sink=PostgresReconciliationSink(db, report.id),
        tolerance=tolerance_val,
    )
    try:
        summary = engine.reconcile_run(
            extract_run_id=str(extract_run.id),
            rules=rules,
            scope="accounting",
            fund_type=fund_type,
            is_new_fund=_is_new_fund(fund, report),
            fund_registry=rules_manager.get_fund_registry(),
            ast_cache=rules_manager.get_ast_cache(),
        )
    finally:
        engine.close()

    db.commit()
    return {
        "recon_run_id": str(summary.recon_run_id),
        "rules_total": summary.rules_total,
        "rules_passed": summary.rules_passed,
        "rules_failed": summary.rules_failed,
        "rules_skipped": summary.rules_skipped,
    }
```

注意：`rules_manager.get_fund_registry()` / `get_ast_cache()` 以 `rules_manager.py` 实际公开方法为准（channel_u_service.py:111-112 有调用先例，照抄即可）。

- [ ] **Step 5: channel_u_service 补跑（Word 提取后已有账务字段的场景）**

在 `channel_u_service.py:125` 的 `engine.close()` 之后插入两行：

```python
    engine.close()

    from app.services.ufa.accounting_recon import run_accounting_reconciliation
    run_accounting_reconciliation(db, report, extract_run)
```

说明：主路径是 Task 6 上传时触发；此处是防御性衔接（extract run 上已存在账务字段时，Word 重提后自动补核）。服务函数内部已含"无账务字段/无规则 → 返回 None"与旧 accounting 运行清理，幂等，不会产生重复运行。

- [ ] **Step 6: 运行测试确认通过 + 回归**

Run: `cd backend && python -m pytest tests/test_accounting_recon.py tests/test_account_data_api.py tests/test_channel_u_service.py tests/test_channel_u_e2e.py -v`
Expected: 全部 PASS（channel U 既有行为不变）

- [ ] **Step 7: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/app/services/ufa/issue_presentation.py backend/app/services/ufa/accounting_recon.py backend/app/services/channel_u_service.py backend/tests/test_accounting_recon.py
git commit -m "feat(account): 打通账务数据勾稽（scope=accounting，上传即核）"
```

---

### Task 8: 前端 — 规则配置页"账务提取规则"

**Files:**
- Create: `frontend/src/api/accountExtractionRules.ts`
- Modify: `frontend/src/views/RulesView.vue`（新增 tab，复用 extraction 区块结构）

**Interfaces:**
- Consumes: Task 4 的 HTTP 接口（形状与 extraction-rules 一致）
- Produces: 前端 api 模块 + RulesView 新 tab `accountExtraction`

- [ ] **Step 1: 新建 api 模块（完整文件）**

```typescript
/**
 * 账务数据提取规则表接口
 * 对接后端 /api/account-extraction-rules（DB 表 ext_account_rule）
 */
import client from './client'

export interface AccountRuleSheet {
  name: string
  rows: number
}

export interface AccountRuleListResult {
  sheet: string
  headers: string[]
  items: Record<string, string>[]
  total: number
  page: number
  page_size: number
  total_pages: number
}

export async function listAccountRuleSheets(): Promise<{ sheets: AccountRuleSheet[]; filename: string }> {
  const res = await client.get('/account-extraction-rules/sheets')
  return res.data
}

export async function listAccountRules(params: {
  sheet?: string
  page?: number
  pageSize?: number
  search?: string
}): Promise<AccountRuleListResult> {
  const queryParams: any = {}
  if (params.sheet) queryParams.sheet = params.sheet
  if (params.page) queryParams.page = params.page
  if (params.pageSize) queryParams.page_size = params.pageSize
  if (params.search) queryParams.search = params.search
  const res = await client.get('/account-extraction-rules', { params: queryParams })
  return res.data
}

export async function addAccountRuleRow(sheet: string, data: Record<string, string>) {
  const res = await client.post('/account-extraction-rules/rows', { data }, { params: { sheet } })
  return res.data
}

export async function updateAccountRuleRow(sheet: string, recordId: string, data: Record<string, string>) {
  const res = await client.put(`/account-extraction-rules/rows/${recordId}`, { data }, { params: { sheet } })
  return res.data
}

export async function deleteAccountRuleRow(sheet: string, recordId: string) {
  const res = await client.delete(`/account-extraction-rules/rows/${recordId}`, { params: { sheet } })
  return res.data
}

export async function exportAccountRuleSheet(sheet: string): Promise<void> {
  const url = `/api/account-extraction-rules/export?sheet=${encodeURIComponent(sheet)}`
  const token = localStorage.getItem('access_token') || ''
  const res = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
  if (!res.ok) throw new Error('导出失败')
  const blob = await res.blob()
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = `账务数据提取规则表_${sheet}.xlsx`
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(link.href)
}

export async function importAccountRuleRows(sheet: string, file: File) {
  const formData = new FormData()
  formData.append('file', file)
  const res = await client.post('/account-extraction-rules/import', formData, {
    params: { sheet },
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 120000,
  })
  return res.data
}
```

- [ ] **Step 2: RulesView.vue 加 tab**

定位现有结构（行号为当前实证，若有漂移按符号搜索）：
- `tabMeta` 定义处（:48 `activeTab` 附近，:77 有取值）：加一项 `accountExtraction: { label: '账务提取', ruleKind: 'accountExtraction' }`，并把 `RuleTabKey`/`TabKey` 类型并集加上 `'accountExtraction'`。
- 数据获取分发处（:365-375 `if (activeTab.value === 'extraction')` 分支链）：加 `else if (activeTab.value === 'accountExtraction')` 分支，调用上一步的 `listAccountRuleSheets` / `listAccountRules`，状态变量复制 extraction 一组（`acctExtSheets`/`acctExtActiveSheet`/`acctExtLoading`/`acctExtError`/`acctExtItems`/`acctExtTotalPages` 等）。
- 模板：复制 `v-if="activeTab === 'extraction'"` 的整张 card（:1549-1718），改为 `v-if="activeTab === 'accountExtraction'"`，绑定全部换成 `acctExt*` 变量与 `accountExtractionRules.ts` 的函数（CRUD 弹窗逻辑同 extraction 区块）。
- 导出/导入按钮处理处（:1238 附近 `tabMeta[activeTab]?.label` 拼接下载名的逻辑无需改；确保导出函数走 `exportAccountRuleSheet`）。

- [ ] **Step 3: 验证**

```bash
cd frontend && npx vue-tsc --noEmit 2>&1 | head -20
npm run build 2>&1 | tail -5
```

随后启动前后端，人工验证：规则配置页 → 账务提取 tab → 列表/新增/编辑（确认编辑后返回 `synced_formulas`）/删除/导出/导入全链路。预期行为与"表格提取规则"tab 一致。

- [ ] **Step 4: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add frontend/src/api/accountExtractionRules.ts frontend/src/views/RulesView.vue
git commit -m "feat(account): 规则配置页新增账务提取规则 tab"
```

---

### Task 9: 前端 — 报告页账务数据上传入口

**Files:**
- Create: `frontend/src/api/accountData.ts`
- Modify: `frontend/src/views/ReportsView.vue`（行操作区加按钮 + 上传弹窗）

**Interfaces:**
- Consumes: Task 6/7 的 HTTP 接口
- Produces:
  - `uploadAccountFiles(reportId: string, files: File[]): Promise<AccountUploadResult>`
  - `listAccountFields(reportId: string): Promise<{ fields: AccountField[]; count: number }>`
  - `clearAccountFields(reportId: string): Promise<{ success: boolean; deleted: number }>`

- [ ] **Step 1: 新建 api 模块（完整文件）**

```typescript
/**
 * 账务数据上传/查询/清空接口
 * 对接后端 /api/reports/{id}/account-files|account-fields
 */
import client from './client'

export interface AccountUploadResult {
  success: boolean
  stored_files: number
  funds_matched: string[]
  fields_persisted: number
  imported_tables: string[]
  skipped_fund_codes: string[]
  errors: string[]
  accounting_recon: {
    recon_run_id: string
    rules_total: number
    rules_passed: number
    rules_failed: number
    rules_skipped: number
  } | null
}

export interface AccountField {
  key: string
  raw_value: string
  numeric_value: number | null
}

export async function uploadAccountFiles(reportId: string, files: File[]): Promise<AccountUploadResult> {
  const formData = new FormData()
  for (const f of files) formData.append('files', f)
  const res = await client.post(`/reports/${reportId}/account-files`, formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 300000,
  })
  return res.data
}

export async function listAccountFields(reportId: string): Promise<{ fields: AccountField[]; count: number }> {
  const res = await client.get(`/reports/${reportId}/account-fields`)
  return res.data
}

export async function clearAccountFields(reportId: string): Promise<{ success: boolean; deleted: number }> {
  const res = await client.delete(`/reports/${reportId}/account-fields`)
  return res.data
}
```

- [ ] **Step 2: ReportsView.vue 加入口与弹窗**

- 行操作区：定位现有行内操作按钮（如「审核」），旁边加：

```html
<button class="btn btn-sm" @click="openAccountModal(row)">账务数据</button>
```

- script 加状态与函数：

```typescript
import { uploadAccountFiles, listAccountFields, clearAccountFields } from '../api/accountData'

const showAccountModal = ref(false)
const accountReport = ref<any>(null)
const accountFiles = ref<File[]>([])
const accountFields = ref<{ key: string; raw_value: string; numeric_value: number | null }[]>([])
const accountUploading = ref(false)

async function openAccountModal(row: any) {
  accountReport.value = row
  showAccountModal.value = true
  const data = await listAccountFields(row.id)
  accountFields.value = data.fields
}

function onAccountFilesChange(e: Event) {
  const input = e.target as HTMLInputElement
  accountFiles.value = input.files ? Array.from(input.files) : []
}

async function doUploadAccount() {
  if (!accountReport.value || accountFiles.value.length === 0) return
  accountUploading.value = true
  try {
    const result = await uploadAccountFiles(accountReport.value.id, accountFiles.value)
    const recon = result.accounting_recon
    toast?.success?.(
      `提取 ${result.fields_persisted} 个账务字段` +
      (recon ? `；账务勾稽 ${recon.rules_passed}/${recon.rules_total} 通过` : '')
    )
    if (result.errors.length) toast?.error?.(result.errors.join('；'))
    const data = await listAccountFields(accountReport.value.id)
    accountFields.value = data.fields
  } catch (err: any) {
    toast?.error?.(err?.response?.data?.detail || '账务数据上传失败')
  } finally {
    accountUploading.value = false
  }
}

async function doClearAccount() {
  if (!accountReport.value) return
  await clearAccountFields(accountReport.value.id)
  accountFields.value = []
  toast?.success?.('已清空账务数据')
}
```

（`toast` 以该文件现有注入方式为准，ReportsView.vue:204 有使用先例。）

- 模板底部（批量上传弹窗 :590 附近之后）加弹窗：

```html
<div v-if="showAccountModal" class="modal-overlay" @click.self="showAccountModal = false">
  <div class="modal">
    <div class="modal-header">📒 账务数据 — {{ accountReport?.fund_name || accountReport?.fund_code }}</div>
    <div class="modal-body">
      <input type="file" multiple accept=".xls,.xlsx" @change="onAccountFilesChange" />
      <button class="btn btn-primary" :disabled="accountUploading || accountFiles.length === 0" @click="doUploadAccount">
        {{ accountUploading ? '上传中…' : '上传并提取' }}
      </button>
      <button class="btn" :disabled="accountFields.length === 0" @click="doClearAccount">清空</button>
      <p class="account-field-count">已提取 {{ accountFields.length }} 个账务字段</p>
      <table v-if="accountFields.length" class="data-table">
        <thead><tr><th>字段</th><th>值</th></tr></thead>
        <tbody>
          <tr v-for="f in accountFields" :key="f.key">
            <td>{{ f.key }}</td>
            <td>{{ f.raw_value }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</div>
```

样式复用现有 `.modal-overlay`/`.modal`/`.data-table`（若无 `.data-table` 类则用批量上传弹窗里已有的表格类名）。

- [ ] **Step 3: 验证**

```bash
cd frontend && npx vue-tsc --noEmit 2>&1 | head -20 && npm run build 2>&1 | tail -5
```

人工链路验证：上传年报 docx → 跑提取 → 报告行「账务数据」→ 上传账务 xlsx → 看到字段数与勾稽通过数 → 审核工作台出现 scope=accounting 的核对结果 → 「清空」后字段与提示消失。

- [ ] **Step 4: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add frontend/src/api/accountData.ts frontend/src/views/ReportsView.vue
git commit -m "feat(account): 报告页账务数据上传/查看/清空入口"
```

---

### Task 10: L3 黄金基准比对 + 文档收尾

**Files:**
- Create: `backend/tests/test_account_extraction_golden.py`
- Create: `backend/tests/fixtures/account/`（合成基准样本生成脚本内嵌于测试，无二进制 fixture）
- Modify: `docs/migration/P0_功能对齐矩阵.md`（G2 标记完成；①账务提取、②账务勾稽、③第 4 张配置表三行更新处置结论）

**Interfaces:**
- Consumes: Task 2 `extract_account_data`、Task 1 `normalize_key/parse_numeric`
- Produces: 黄金基准测试套件（覆盖矩阵：逐行/汇总/汇总除数/多 sheet 拼接/序号去重/全角符号 key/公式回退/基金代码两来源/关键词优先级）

- [ ] **Step 1: 源侧基准值确认**

用源程序环境对同一批合成样本跑 `extract_account_data`，记录输出（在源项目目录 `python` 环境手工执行一次，样本由测试里的构造函数生成——把构造代码临时复制到源环境跑）。将源输出逐 key 固化为测试期望。若源环境不可用，则以 Task 2 已通过的单元测试期望为准，并在测试 docstring 标注"期望值由源码语义人工推导，未经源程序实跑"——**优先实跑**，这是 L3 的意义。

- [ ] **Step 2: 写黄金基准测试**

结构（每个 case：构造 xlsx → 跑提取 → 全量 dict 比对，不得只断言部分 key）：

```python
"""L3 黄金基准：目标提取器输出与源 app_web_v4.py 基准输出全量一致。

基准来源：2026-07-1x 在源项目环境对相同样本实跑 extract_account_data 的输出。
"""
import io
import openpyxl
import pytest

from fund_extractor.account import AccountRule, extract_account_data

# 每个 case: (文件名, sheets: {name: rows}, rules, expected_data, expected_tables)
GOLDEN_CASES = [
    # case 1: 逐行 + 全角符号规范化 + 序号去重 + 多 sheet 拼接（基准值待 Step 1 实跑固化）
    # case 2: 汇总/2 + 文本单元格跳过
    # case 3: 基金代码来自表格内容
    # case 4: 公式回退 =C2/C3*100
    # case 5: 关键词优先级（资产负债表;合并 优于 资产负债表）
]
```

逐个 case 填实（复用 Task 2 测试里的构造辅助，但 expected 为完整 dict 等值断言 `result.data == expected`）。

- [ ] **Step 3: 运行 + 全量回归**

Run: `cd backend && python -m pytest tests/test_account_extraction_golden.py -v && python -m pytest tests/ -x -q`
Expected: 新增 PASS 且全量无回归

- [ ] **Step 4: 更新 P0_功能对齐矩阵.md**

- ①账务数据提取行：处置改为 `已覆盖（2026-07-1x 回填：fund_extractor/account/ + ext_account_rule + /api/reports/{id}/account-files）`
- ②账务数据勾稽核对行：改为 `已覆盖（scope=accounting，上传即核；channel_u 衔接）`
- ③配置表导入导出行：`部分覆盖（3/4）` → `已覆盖（4/4）`
- 汇总表 G2 行：按 G3-G6 的格式划线标记完成，附证据文件与测试数

- [ ] **Step 5: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/tests/test_account_extraction_golden.py docs/migration/P0_功能对齐矩阵.md
git commit -m "test(account): L3 黄金基准比对；P0 矩阵 G2 标记完成"
```

---

## 依赖顺序与并行性

```
Task 1 → Task 2 → Task 6 ─┐
Task 3 → Task 4 → Task 5 ─┤→ Task 7 → Task 9 ─┐
                          └───────────────────┴→ Task 10
                                    Task 8（仅需 Task 4，可并行）
```

- Task 4/5 与 Task 6 之间的"占位文件先后手"已在各 Task 步骤内处理（Task 4 Step 5 建 sync 占位；Task 6 Step 4 建 recon 占位），按顺序执行不会出现 import 断链。
- Task 8 与 Task 6/7 可并行；Task 9 依赖 Task 7（响应里含 `accounting_recon`）。
