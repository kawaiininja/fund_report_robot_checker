# G1 审计报告提取回填 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把源项目的审计报告提取（Word 表格→选择性命名→压缩汇总 key=value）逐字移植到 `fund_extractor/audit/`，打通上传路由、审计报告勾稽（scope="audit"）、前端上传入口与导出端点。

**Architecture:** 镜像 G2 账务数据提取的落位方式：库层 `backend/src/fund_extractor/audit/` 纯函数三阶段管线（extract → selective → compress，源 `sdata` 会话态改为显式参数/返回值）；服务层 `audit_service.py` 负责规则加载（既有 `ExtNamingRule`/`ExtElementRule` 表，report_type='审计报告'）、上传存储、`UFAFieldValue` 持久化（category='审计报告'，replace 语义）；勾稽经 `audit_recon.py` 复用 `ReconciliationEngine` + `ReconAuditReportRule`；路由 `audit_data.py` 挂 `/api/reports/{id}/audit-files|audit-fields`。

**Tech Stack:** FastAPI / SQLAlchemy / python-docx / openpyxl / fund_extractor.reconciliation / Vue 3 + TS / vitest。

**已确认事实（实施时直接使用，勿再发明）:**
- 源三锚点（只读取材，不得修改源文件）：`extract_audit_one`（`app_web_v4.py:999-1014`）、`selective_audit_one`（:1017-1074）、压缩的**活路径**是 `compress_one` 的审计分支（:1465-1674，7.3 合并段 :1506-1563）。源文件另有一个 `compress_audit_one`（:1077-1311）是**死代码**（实时流程不调），本计划移植活路径。
- 审计勾稽公式形态（权威 `docs/rule_engine/勾稽规则表.xlsx` 审计报告勾稽 sheet，149 条）：`审计报告_7.1 资产负债表_货币资金_本年度 = 7.1 资产负债表_货币资金_本年度`，无跨期前缀——**单份审计报告**场景，key 前缀 `审计报告_`。
- 提取规则已在 DB：`ExtNamingRule`（`models.py:1140`，report_type='审计报告'，`keywords`/`table_names` JSON 数组）与 `ExtElementRule`（`models.py:1114`，`table_name`/`total_cols`/`item_col`/`data_start_col`/`item_start_row`/`column_names` JSON/`split_col`/`split_keyword`）。权威 xlsx 两 merged sheet 已含审计报告行（命名 115 行、要素 116 行，全类型合计）。**不需要新建规则表**。
- 规则管理 UI 已有（RulesView 提取规则页），**不需要前端规则页**。
- 目标引擎 lookup 已能匹配原始 key（G2 账务 key 同模式已验证）；`normalize_key`/`parse_numeric` 已有逐字移植版 `fund_extractor/account/normalize.py`，**直接复用，不得再拷贝**。
- scope 映射表 `RECON_SCOPE_SHEETS`（`app/services/ufa/issue_presentation.py:20-24`）当前只有 current/cross/accounting，需加 `"audit": "审计报告勾稽"`。
- G2 镜像模板：`app/services/ufa/account_service.py`（规则加载/存储/持久化/编排）、`app/services/ufa/accounting_recon.py`（勾稽编排）、`app/routers/account_data.py`（上传/查询/清空路由）、`frontend/src/api/accountData.ts`。
- 导出响应构造器 `_export_response(filename, headers, rows, fmt)` 在 `app/routers/reconciliation.py:367`，直接 import 复用。
- 模型 seed 模式见 `backend/tests/test_accounting_recon.py:19-39`（Fund/Report/UFAExtractionRun/UFAFieldValue）。
- 测试库 SQLite；JSONB 列在 SQLite 下以 JSON 存储，读写 list 即可。

## Global Constraints

- 所有路径相对于仓库根 `/Users/amonmiao/Downloads/年报核对程序/数字员工/`；后端命令在 `backend/` 下执行，前端在 `frontend/`。
- 源 `年报核对程序/app_web_v4.py` 是**只读**取材参考，不得修改。提取语义（normalize/selective/compress/process_rows_v2）要求与源逐字一致，以保证后续 L3 黄金基准与源输出可比对。
- 公式解析/求值只允许经 `fund_extractor.reconciliation`；不得出现新引擎。
- `normalize_key`/`parse_numeric` 复用 `fund_extractor.account.normalize`，禁止第二份拷贝。
- 新端点认证与 G2 对齐：`require_role("admin", "auditor", "fund_accountant")`（上传/查询/清空）；导出端点用 `get_current_user`（与 G5 一致）。
- 回归基线：后端存在预存失败（28 failed + 15 errors + `test_channel_u_e2e.py` 收集错误，PG/环境相关）；前端 `npm run build` 干净、vitest 198/198。**不得新增失败**。
- 测试命令：后端 `cd backend && python -m pytest tests/<file> -v`；前端 `cd frontend && npx vue-tsc --noEmit` + `npx vitest run <file>`。
- 提交信息遵循仓库 git log 风格（如 `feat(audit): ...`），每个 Task 结束至少一次提交。

---

### Task 1: 库层 — audit 包骨架 + helpers + Word 表格提取

**Files:**
- Create: `backend/src/fund_extractor/audit/__init__.py`
- Create: `backend/src/fund_extractor/audit/helpers.py`
- Create: `backend/src/fund_extractor/audit/extract.py`
- Test: `backend/tests/test_audit_extract.py`

**Interfaces:**
- Consumes: `fund_extractor.account.normalize.parse_numeric`（既有，逐字移植版）
- Produces:
  - `replace_year(text, report_year)` — 与源 :225-230 逐字一致
  - `merge_ab_columns(sheet)` — 与源 :1395-1405 逐字一致
  - `find_extraction_rule(sheet_name, max_column, rules) -> dict | None` — 与源 :1408-1415 逐字一致；`rules` 为源形态 dict 列表
  - `build_dynamic_col_name_map(rule, actual_max_col) -> dict[int, str]` — 与源 :1418-1423 逐字一致
  - `process_rows_v2(sheet, sheet_name, project_col_idx, start_row, end_row, col_name_map, target_sheet, skip_numbering=False, key_prefix='', report_year='') -> int` — 与源 :1426-1462 逐字一致（删除未使用的 `sdata` 形参）
  - `extract_audit_fund_name(word_path) -> str` — 与源 :965-984 逐字一致
  - `extract_audit_one(word_path) -> tuple[Workbook | None, str]` — 源 :999-1014 的纯函数化：返回 (workbook, fund_full_name)，无表格时 `(None, "")`

**规则 dict 形态（全计划统一，源形态）:**
- 命名规则：`{'keyword': '关键词1&关键词2', 'names': ['7.1 资产负债表', ...]}`
- 要素规则：`{'keyword': str, 'col_count': int | 'X', 'project_col': 'A'|'B', 'data_start_col_idx': int (1-based), 'data_start_row': int, 'col_name_map': {列号int: 列名str}, 'split_col': str|None, 'split_keyword': str|None}`

- [ ] **Step 1: 写失败测试 test_audit_extract.py**

```python
"""audit 库层：helpers + Word 表格提取（源语义回归）。"""
from docx import Document

from fund_extractor.audit import extract_audit_fund_name, extract_audit_one
from fund_extractor.audit.helpers import (
    build_dynamic_col_name_map,
    find_extraction_rule,
    merge_ab_columns,
    process_rows_v2,
    replace_year,
)


def _make_docx(path, paragraphs=(), tables=()):
    """tables: list of list[list[str]]（每个元素一张表的行x列）。"""
    doc = Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    for table_rows in tables:
        t = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r, row in enumerate(table_rows):
            for c, val in enumerate(row):
                t.cell(r, c).text = val
    doc.save(str(path))
    return str(path)


class TestReplaceYear:
    def test_basic(self):
        assert replace_year("2024年数据_2023年数据_2022年数据", "2024") == "本年数据_去年数据_前年数据"

    def test_empty_year_uses_last_year(self, monkeypatch):
        class FakeNow:
            year = 2025
        import fund_extractor.audit.helpers as h
        monkeypatch.setattr(h, "datetime", type("D", (), {"now": staticmethod(lambda: FakeNow())}))
        assert replace_year("2024年", "") == "本年"

    def test_bad_year_returns_text(self):
        assert replace_year("2024年", "abc") == "2024年"


class TestFindExtractionRule:
    RULES = [
        {"keyword": "资产负债表", "col_count": 4},
        {"keyword": "利润表", "col_count": "X"},
    ]

    def test_exact_col_count_first(self):
        assert find_extraction_rule("7.1 资产负债表", 4, self.RULES)["keyword"] == "资产负债表"

    def test_fallback_x(self):
        assert find_extraction_rule("7.2 利润表", 99, self.RULES)["col_count"] == "X"

    def test_no_match(self):
        assert find_extraction_rule("9.9 其他", 4, self.RULES) is None


class TestBuildDynamicColNameMap:
    def test_maps_from_data_start_col(self):
        rule = {"data_start_col_idx": 2, "col_name_map": {2: "本年度", 3: "上年度"}}
        assert build_dynamic_col_name_map(rule, 4) == {2: "本年度", 3: "上年度"}

    def test_truncates_to_base_names(self):
        rule = {"data_start_col_idx": 2, "col_name_map": {2: "本年度", 3: "上年度"}}
        assert build_dynamic_col_name_map(rule, 10) == {2: "本年度", 3: "上年度"}


class TestMergeAbColumns:
    def test_merge_and_delete_col(self):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        ws.append(["资", "产总计", 100])
        ws.append(["负债合计", None, 200])
        merge_ab_columns(ws)
        assert ws.cell(row=1, column=1).value == "资产总计"
        assert ws.cell(row=1, column=2).value == 100
        assert ws.cell(row=2, column=1).value == "负债合计"


class TestProcessRowsV2:
    def _sheet(self, rows):
        from openpyxl import Workbook
        wb = Workbook()
        ws = wb.active
        for row in rows:
            ws.append(row)
        return ws

    def test_basic_key_value(self):
        from openpyxl import Workbook
        src = self._sheet([
            ["项目", "本年度"],
            ["货币资金", "1,234.5"],
        ])
        wb = Workbook()
        target = wb.active
        n = process_rows_v2(src, "7.1 资产负债表", 1, 2, 2, {2: "本年度"}, target, key_prefix="审计报告_")
        assert n == 1
        assert list(target.iter_rows(values_only=True)) == [("审计报告_7.1 资产负债表_货币资金_本年度", 1234.5)]

    def test_code_row_keeps_text(self):
        from openpyxl import Workbook
        src = self._sheet([
            ["项目", "本年度"],
            ["基金主代码", "018456"],
        ])
        wb = Workbook()
        target = wb.active
        process_rows_v2(src, "7.1 资产负债表", 1, 2, 2, {2: "本年度"}, target, key_prefix="审计报告_")
        assert list(target.iter_rows(values_only=True)) == [("审计报告_7.1 资产负债表_基金主代码_本年度", "018456")]

    def test_duplicate_names_get_cn_suffix_when_not_skipped(self):
        from openpyxl import Workbook
        src = self._sheet([
            ["项目", "本年度"],
            ["股票投资", 1],
            ["股票投资", 2],
        ])
        wb = Workbook()
        target = wb.active
        process_rows_v2(src, "7.4 表", 1, 2, 3, {2: "本年度"}, target, key_prefix="审计报告_")
        keys = [r[0] for r in target.iter_rows(values_only=True)]
        assert keys == ["审计报告_7.4 表_股票投资_本年度", "审计报告_7.4 表_股票投资二_本年度"]


class TestExtractAuditOne:
    def test_tables_to_sheets_and_fund_name(self, tmp_path):
        path = _make_docx(
            tmp_path / "audit.docx",
            paragraphs=["某某基金管理有限公司", "进取一号私募证券投资基金", "2024年度审计报告"],
            tables=[
                [["项目", "本年度"], ["货币资金", "1000"]],
                [["项目", "本期"], ["收入", "50"]],
            ],
        )
        wb, fund_name = extract_audit_one(path)
        assert fund_name == "进取一号私募证券投资基金"
        assert wb.sheetnames == ["表格1", "表格2"]
        assert [c.value for c in wb["表格1"][1]] == ["项目", "本年度"]
        assert wb["表格2"].cell(row=2, column=2).value == "50"

    def test_no_tables_returns_none(self, tmp_path):
        path = _make_docx(tmp_path / "empty.docx", paragraphs=["没有任何表格"])
        wb, fund_name = extract_audit_one(path)
        assert wb is None and fund_name == ""

    def test_fund_name_cut_at_first_chinese(self, tmp_path):
        path = _make_docx(tmp_path / "f.docx", paragraphs=["Audit of 华夏成长灵活配置混合型证券投资基金年报"])
        assert extract_audit_fund_name(path) == "华夏成长灵活配置混合型证券投资基金"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_audit_extract.py -v`
Expected: FAIL（`ModuleNotFoundError: fund_extractor.audit`）

- [ ] **Step 3: 实现 audit/__init__.py / helpers.py / extract.py**

`backend/src/fund_extractor/audit/__init__.py`：

```python
"""审计报告提取 — 逐字移植自源 app_web_v4.py 的 extract/selective/compress 审计流程。"""

from .extract import extract_audit_fund_name, extract_audit_one  # noqa: F401
from .selective import selective_audit_one  # noqa: F401
from .compress import compress_audit_one  # noqa: F401
```

`backend/src/fund_extractor/audit/helpers.py`（逐字移植，注意 `process_rows_v2` 删除源签名中未使用的 `sdata` 形参）：

```python
"""审计报告提取辅助函数 — 逐字移植自源 app_web_v4.py。

禁止"改进"：审计勾稽公式的字段名与提取 key 的匹配依赖与源完全一致的行为。
"""

import re
from datetime import datetime

from fund_extractor.account.normalize import parse_numeric

_RE_FUND_DATE = re.compile(r'(基金合同生效日)[（(]?\d{4}年\d{1,2}月\d{1,2}日[）)]?')
_CN_NUMS = ['一', '二', '三', '四', '五', '六', '七', '八', '九', '十',
            '十一', '十二', '十三', '十四', '十五', '十六', '十七', '十八', '十九', '二十']


def replace_year(text, report_year):
    """与源 :225-230 逐字一致。"""
    try:
        base_year = int(report_year) if report_year else datetime.now().year - 1
    except (ValueError, AttributeError):
        return text
    return text.replace(f"{base_year}年", "本年").replace(f"{base_year - 1}年", "去年").replace(f"{base_year - 2}年", "前年")


def merge_ab_columns(sheet):
    """与源 :1395-1405 逐字一致。"""
    for row in sheet.iter_rows(min_row=1, max_row=sheet.max_row, max_col=2):
        a_val = row[0].value
        b_val = row[1].value if len(row) > 1 else None
        a_str = str(a_val).strip() if a_val else ""
        b_str = str(b_val).strip() if b_val else ""
        if a_str and b_str:
            row[0].value = a_str if a_str == b_str else a_str + b_str
        elif b_str:
            row[0].value = b_str
    sheet.delete_cols(2, 1)


def find_extraction_rule(sheet_name, max_column, rules):
    """与源 :1408-1415 逐字一致。"""
    for rule in rules:
        if rule['keyword'] in sheet_name and rule['col_count'] == max_column:
            return rule
    for rule in rules:
        if rule['keyword'] in sheet_name and rule['col_count'] == 'X':
            return rule
    return None


def build_dynamic_col_name_map(rule, actual_max_col):
    """与源 :1418-1423 逐字一致。"""
    ds_idx = rule['data_start_col_idx']
    base_map = rule['col_name_map']
    base_names = [base_map[k] for k in sorted(base_map.keys())]
    actual_data_cols = actual_max_col - (ds_idx - 1)
    return {ds_idx + i: base_names[i] for i in range(min(actual_data_cols, len(base_names)))}


def process_rows_v2(sheet, sheet_name, project_col_idx, start_row, end_row,
                    col_name_map, target_sheet, skip_numbering=False, key_prefix='', report_year=''):
    """与源 :1426-1462 逐字一致（删除未使用的 sdata 形参）。"""
    count = 0
    precision = 6 if '3.2.1' in sheet_name and '净值增长率' in sheet_name else 4
    name_occurrences = {}
    for row in range(start_row, end_row + 1):
        val = sheet.cell(row=row, column=project_col_idx).value
        if not val:
            continue
        name = _RE_FUND_DATE.sub(r'\1', str(val).strip()) if '基金合同生效日' in str(val) else str(val).strip()
        if name and name != '项目':
            name_occurrences[name] = name_occurrences.get(name, 0) + 1
    name_counters = {}
    for row in range(start_row, end_row + 1):
        val = sheet.cell(row=row, column=project_col_idx).value
        if not val:
            continue
        raw_project_name = str(val).strip()
        if not raw_project_name or raw_project_name == '项目':
            continue
        project_name = _RE_FUND_DATE.sub(r'\1', raw_project_name) if '基金合同生效日' in raw_project_name else raw_project_name
        if not skip_numbering and name_occurrences.get(project_name, 0) > 1:
            name_counters[project_name] = name_counters.get(project_name, 0) + 1
            idx = name_counters[project_name] - 1
            suffix = _CN_NUMS[idx] if idx < len(_CN_NUMS) else str(idx + 1)
            project_name = f"{project_name}{suffix}"
        keep_text_row = '代码' in raw_project_name
        for col, col_name in col_name_map.items():
            cell_value = sheet.cell(row=row, column=col).value
            if keep_text_row or '代码' in col_name:
                value = str(cell_value).strip() if cell_value is not None else ''
            else:
                value = parse_numeric(cell_value, precision) if cell_value is not None else 0
            key = replace_year(f"{key_prefix}{sheet_name}_{project_name}_{col_name}", report_year)
            target_sheet.append([key, value])
            count += 1
    return count
```

`backend/src/fund_extractor/audit/extract.py`：

```python
"""步骤一：审计报告 Word 表格提取 — 逐字移植自源 :965-1014。"""

from docx import Document
from openpyxl import Workbook


def extract_audit_fund_name(word_path):
    """从审计报告Word文档开头提取基金全称（到'投资基金'截止，包含这4个字）。与源逐字一致。"""
    doc = Document(word_path)
    for para in doc.paragraphs:
        text = para.text.strip()
        if not text:
            continue
        idx = text.find('投资基金')
        if idx >= 0:
            end_pos = idx + len('投资基金')
            substring = text[:end_pos]
            first_cn = None
            for i, ch in enumerate(substring):
                if '一' <= ch <= '鿿':
                    first_cn = i
                    break
            if first_cn is not None:
                return substring[first_cn:]
            return substring
    return ""


def extract_audit_one(word_path):
    """从审计报告Word提取表格到Workbook，同时提取基金全称。

    源 :999-1014 的纯函数化：sdata['extract_wbs'][prefix] 改为返回值。
    返回 (workbook, fund_full_name)；无表格时 (None, "")。
    """
    doc = Document(word_path)
    tables = doc.tables
    if not tables:
        return None, ""
    wb = Workbook()
    wb.remove(wb.active)
    for i, table in enumerate(tables, 1):
        new_sheet = wb.create_sheet(title=f"表格{i}")
        for row in table.rows:
            new_sheet.append([cell.text.strip() if cell.text and cell.text.strip() else None for cell in row.cells])
    fund_full_name = extract_audit_fund_name(word_path)
    return wb, fund_full_name
```

注意：源 :977 的 `'一' <= ch <= '鿿'` 即 `一`—`鿿` 的 CJK 区间，移植时保留源字面量形式（源文件写的是 `一`/`鿿` 转义，二者等价，用转义形式 `'一' <= ch <= '鿿'` 亦可，保持与源逐字）。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_audit_extract.py -v`
Expected: PASS（约 12 例）

- [ ] **Step 5: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/src/fund_extractor/audit/ backend/tests/test_audit_extract.py
git commit -m "feat(audit): 审计报告提取库层 — helpers + Word 表格提取（逐字移植）"
```

---

### Task 2: 库层 — selective_audit_one + compress_audit_one

**Files:**
- Create: `backend/src/fund_extractor/audit/selective.py`
- Create: `backend/src/fund_extractor/audit/compress.py`
- Test: `backend/tests/test_audit_selective.py`、`backend/tests/test_audit_compress.py`

**Interfaces:**
- Consumes: Task 1 的 `helpers`（merge_ab_columns/find_extraction_rule/build_dynamic_col_name_map/process_rows_v2）
- Produces:
  - `selective_audit_one(source_wb, naming_rules: list[dict]) -> tuple[Workbook, list[str]]` — 返回 (命名后 wb, ambiguous_alerts)
  - `compress_audit_one(source_wb, rules: list[dict], key_prefix='审计报告_', report_year='') -> dict` — 返回 `{'wb': Workbook, 'fund_code': str, 'report_type': '审计报告', 'unmatched': list[str], 'data': dict[str, Any]}`；**会原地修改传入的 source_wb**（7.3 合并段，与源一致）

**移植要点（compress）:** 源活路径是 `compress_one(report_type='审计报告')`（:1465-1674）。移植内容：
1. 份额数量探测段（:1475-1493，审计报告一般无 2.1 sheet → 不产出，但保留代码保持逐字）
2. 7.3 本期/上期预合并段（:1506-1563，源 `if report_type == '审计报告':` 守卫恒真，去掉守卫加注释）
3. sheet_rename_map 段（:1564-1570）
4. 主循环（:1572-1638）— **不移植** is_31_sheet 分支（:1584-1594）：审计报告无「3.1 主要会计数据」表，源审计流程该分支不可达（已确认的合理裁剪，不是遗漏）
5. 排序 + fund_code 提取（:1642-1674），另把排序后行建成 `data` dict

- [ ] **Step 1: 写失败测试 test_audit_selective.py**

```python
"""selective_audit_one — 源 :1017-1074 语义回归。"""
from openpyxl import Workbook

from fund_extractor.audit.selective import selective_audit_one


def _wb(sheets: dict[str, list[list]]) -> Workbook:
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(title=name)
        for row in rows:
            ws.append(row)
    return wb


def test_keyword_match_and_rename():
    src = _wb({
        "表格1": [["7.1 资产负债表"], ["货币资金", "100"]],
        "表格2": [["其他内容"]],
    })
    rules = [{"keyword": "资产负债表&货币资金", "names": ["7.1 资产负债表"]}]
    target, alerts = selective_audit_one(src, rules)
    assert alerts == []
    assert target.sheetnames == ["7.1 资产负债表"]
    assert [c.value for c in target["7.1 资产负债表"][2]] == ["货币资金", "100"]


def test_fullwidth_keyword_normalization():
    src = _wb({"表格1": [["利润表(本期)"]]})
    rules = [{"keyword": "利润表（本期）", "names": ["7.2 利润表"]}]
    target, alerts = selective_audit_one(src, rules)
    assert target.sheetnames == ["7.2 利润表"]


def test_ambiguous_alert_when_more_sheets_than_names():
    src = _wb({
        "表格1": [["资产负债表"]],
        "表格2": [["资产负债表"]],
        "表格3": [["资产负债表"]],
    })
    rules = [{"keyword": "资产负债表", "names": ["7.1 资产负债表"]}]
    target, alerts = selective_audit_one(src, rules)
    assert len(alerts) == 1 and "3 个表格" in alerts[0]
    assert target.sheetnames == ["7.1 资产负债表"]


def test_duplicate_final_name_alert():
    src = _wb({"表格1": [["利润表"]], "表格2": [["利润表"]]})
    rules = [
        {"keyword": "利润表", "names": ["7.2 利润表", "7.2 利润表"]},
    ]
    target, alerts = selective_audit_one(src, rules)
    assert any("重复" in a for a in alerts)
    assert target.sheetnames == ["7.2 利润表"]


def test_illegal_sheet_name_chars_replaced():
    src = _wb({"表格1": [["净值"]]})
    rules = [{"keyword": "净值", "names": ["3.2 净值/增长率"]}]
    target, _ = selective_audit_one(src, rules)
    assert target.sheetnames == ["3.2 净值_增长率"]
```

- [ ] **Step 2: 写失败测试 test_audit_compress.py**

```python
"""compress_audit_one — 源 compress_one 审计分支（:1465-1674）语义回归。"""
from openpyxl import Workbook

from fund_extractor.audit.compress import compress_audit_one


def _wb(sheets: dict[str, list[list]]) -> Workbook:
    wb = Workbook()
    wb.remove(wb.active)
    for name, rows in sheets.items():
        ws = wb.create_sheet(title=name)
        for row in rows:
            ws.append(row)
    return wb


RULES_71 = {
    "keyword": "7.1 资产负债表", "col_count": 3, "project_col": "A",
    "data_start_col_idx": 2, "data_start_row": 2,
    "col_name_map": {2: "本年度", 3: "上年度"}, "split_col": None, "split_keyword": None,
}


def test_basic_compress_and_sort():
    src = _wb({
        "7.1 资产负债表": [
            ["项目", "本年度", "上年度"],
            ["基金主代码", "018456", "018456"],
            ["货币资金", "1,000", "900"],
        ],
    })
    out = compress_audit_one(src, [RULES_71], report_year="2024")
    assert out["report_type"] == "审计报告"
    assert out["fund_code"] == "018456"
    assert out["unmatched"] == []
    assert out["data"]["审计报告_7.1 资产负债表_货币资金_本年度"] == 1000
    assert out["data"]["审计报告_7.1 资产负债表_货币资金_上年度"] == 900
    assert out["data"]["审计报告_7.1 资产负债表_基金主代码_本年度"] == "018456"
    # 汇总 sheet 表头
    assert [c.value for c in out["wb"]["汇总"][1]] == ["项目定位", "数据"]


def test_unmatched_sheet_reported():
    src = _wb({"9.9 未知表": [["a", "b"]]})
    out = compress_audit_one(src, [RULES_71])
    assert out["unmatched"] == ["9.9 未知表(列数=2)"]
    assert out["data"] == {}


def test_split_table_year_suffix():
    rules = [{
        "keyword": "7.2 利润表", "col_count": 2, "project_col": "A",
        "data_start_col_idx": 2, "data_start_row": 2,
        "col_name_map": {2: "金额"}, "split_col": "A", "split_keyword": "上年度",
    }]
    src = _wb({
        "7.2 利润表": [
            ["项目", "金额"],
            ["收入", "100"],
            ["上年度", None],
            ["收入", "80"],
        ],
    })
    out = compress_audit_one(src, rules)
    assert out["data"]["审计报告_7.2 利润表_收入_金额本年度"] == 100
    assert out["data"]["审计报告_7.2 利润表_收入_金额上年度"] == 80


def test_73_current_prior_merge():
    rules = [{
        "keyword": "7.3 净资产变动表", "col_count": 2, "project_col": "A",
        "data_start_col_idx": 2, "data_start_row": 2,
        "col_name_map": {2: "金额"}, "split_col": "A", "split_keyword": "上年度",
    }]
    src = _wb({
        "7.3 净资产变动表-本期": [
            ["项目", "金额"],
            ["期初净资产", "1000"],
        ],
        "7.3 净资产变动表-上期": [
            ["项目", "金额"],
            ["期初净资产", "900"],
        ],
    })
    out = compress_audit_one(src, rules)
    assert out["data"]["审计报告_7.3 净资产变动表_期初净资产_金额本年度"] == 1000
    assert out["data"]["审计报告_7.3 净资产变动表_期初净资产_金额上年度"] == 900


def test_replace_year_in_keys():
    src = _wb({
        "7.1 资产负债表": [
            ["项目", "本年度"],
            ["2024年货币资金", "100"],
        ],
    })
    rules = [dict(RULES_71, col_count=2, col_name_map={2: "本年度"})]
    out = compress_audit_one(src, rules, report_year="2024")
    assert "审计报告_7.1 资产负债表_本年货币资金_本年度" in out["data"]
```

- [ ] **Step 3: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_audit_selective.py tests/test_audit_compress.py -v`
Expected: FAIL（`ModuleNotFoundError: fund_extractor.audit.selective`）

- [ ] **Step 4: 实现 selective.py**

```python
"""步骤二：审计报告选择性提取 — 逐字移植自源 :1017-1074。

sdata/prefix 会话态改为显式参数；load_naming_rules 由调用方注入。
"""

import re

from openpyxl import Workbook


def selective_audit_one(source_wb, naming_rules):
    """审计报告选择性提取，使用审计报告命名规则。

    返回 (target_wb, ambiguous_alerts)。与源逐字一致。
    """
    target_wb = Workbook()
    target_wb.remove(target_wb.active)
    used_sheets = set()
    sheet_text_cache = {}
    for sheet_name in source_wb.sheetnames:
        texts = []
        for row in source_wb[sheet_name].iter_rows(values_only=True):
            if row:
                texts.extend(str(cell) for cell in row if cell)
        raw_text = ' '.join(texts)
        normalized = raw_text.replace('\n', ' ').replace('\r', ' ')
        normalized = normalized.replace('“', '"').replace('”', '"').replace('‘', "'").replace('’', "'")
        normalized = normalized.replace('（', '(').replace('）', ')').replace('【', '[').replace('】', ']')
        normalized = re.sub(r'\s+', ' ', normalized)
        sheet_text_cache[sheet_name] = normalized
    ambiguous_alerts = []
    for rule in naming_rules:
        raw_keywords = [kw.strip() for kw in rule['keyword'].split('&') if kw.strip()]
        keywords = []
        for kw in raw_keywords:
            nk = kw.replace('\n', ' ').replace('\r', ' ')
            nk = nk.replace('“', '"').replace('”', '"').replace('‘', "'").replace('’', "'")
            nk = nk.replace('（', '(').replace('）', ')').replace('【', '[').replace('】', ']')
            nk = re.sub(r'\s+', ' ', nk).strip()
            keywords.append(nk)
        matched_sheets = []
        for sheet_name in source_wb.sheetnames:
            if sheet_name in used_sheets:
                continue
            all_text = sheet_text_cache[sheet_name]
            all_text_nospace = all_text.replace(' ', '')
            if all(kw in all_text or kw.replace(' ', '') in all_text_nospace for kw in keywords):
                matched_sheets.append(sheet_name)
        if len(matched_sheets) > 1 and len(rule['names']) < len(matched_sheets):
            ambiguous_alerts.append(f"关键词「{rule['keyword']}」匹配到 {len(matched_sheets)} 个表格，但名称列只配了 {len(rule['names'])} 个，多出的表格已跳过")
        for i, sheet_name in enumerate(matched_sheets):
            if i < len(rule['names']) and rule['names'][i]:
                new_name = rule['names'][i]
            else:
                continue
            used_sheets.add(sheet_name)
            final_name = new_name.replace('/', '_').replace('\\', '_').replace('?', '_').replace('*', '_').replace('[', '_').replace(']', '_').replace(':', '_')
            if final_name in target_wb.sheetnames:
                ambiguous_alerts.append(f"表格名称「{final_name}」重复，请检查命名规则配置")
                continue
            new_sheet = target_wb.create_sheet(title=final_name)
            for row in source_wb[sheet_name].iter_rows(values_only=True):
                new_sheet.append(row)
    return target_wb, ambiguous_alerts
```

（源中的全角字符替换字面量如 `‘’“”（）【】` 与上文一致；若编辑器显示为转义，使用 `‘` 等等价形式亦可。）

- [ ] **Step 5: 实现 compress.py**

```python
"""步骤三：审计报告压缩汇总 — 逐字移植自源 compress_one 的审计分支（:1465-1674）。

与源的差异（均已确认的裁剪，非遗漏）：
- 去掉 sdata/rules_31/dict_key/report_type/is_history 形参；report_type 恒为 '审计报告'。
- 不移植 is_31_sheet 分支（源 :1584-1594）：审计报告无「3.1 主要会计数据」表，该分支不可达。
- 返回值从写 sdata['compress_wbs'] 改为返回 dict，并附带排序后的 data 字典。
注意：与源一致，本函数会原地修改传入的 source_wb（7.3 合并段）。
"""

from openpyxl import Workbook

from .helpers import (
    build_dynamic_col_name_map,
    find_extraction_rule,
    merge_ab_columns,
    process_rows_v2,
)


def compress_audit_one(source_wb, rules, key_prefix='审计报告_', report_year=''):
    """审计报告压缩汇总。返回 {'wb', 'fund_code', 'report_type', 'unmatched', 'data'}。"""
    target_wb = Workbook()
    target_sheet = target_wb.active
    target_sheet.title = "汇总"
    target_sheet.append(["项目定位", "数据"])

    # 源 :1475-1493 份额数量探测（审计报告一般无 2.1 sheet，保留以保持逐字）
    col_count_21 = None
    for sname in source_wb.sheetnames:
        if '2.1' in sname and '基金基本情况' in sname:
            col_count_21 = source_wb[sname].max_column
            break
    share_count = None
    if col_count_21 and col_count_21 > 1:
        share_count = col_count_21 - 1
    if share_count is not None:
        target_sheet.append(["份额数量", share_count])

    total_cells = 0
    matched_count = 0
    unmatched_sheets = []

    # 审计报告：7.1/7.2/7.3子表合并为统一名称（源 :1499-1504）
    merge_prefix_map = {
        '7.1': '7.1 资产负债表',
        '7.2': '7.2 利润表',
        '7.3': '7.3 净资产变动表',
    }
    sheet_rename_map = {}
    # 源 :1506「if report_type == '审计报告':」守卫恒真，去掉守卫
    current_73 = None
    prior_73 = None
    _73_sheets = [sn for sn in source_wb.sheetnames if sn.startswith('7.3 ') or sn.startswith('7.3_') or sn.startswith('7.3-')]
    for sn in _73_sheets:
        if '本期' in sn:
            current_73 = sn
        elif '上期' in sn:
            prior_73 = sn
    if not (current_73 and prior_73) and len(_73_sheets) >= 2:
        current_73 = _73_sheets[0]
        prior_73 = _73_sheets[1]
    if current_73 and prior_73:
        _r73 = find_extraction_rule('7.3 净资产变动表', source_wb[current_73].max_column, rules)
        if _r73 and _r73['col_count'] == 'X':
            _r73_col_map = build_dynamic_col_name_map(_r73, source_wb[current_73].max_column)
        elif _r73:
            _r73_col_map = _r73['col_name_map']
        else:
            _r73_col_map = {}
        merged_73 = Workbook()
        merged_73_ws = merged_73.active
        merged_73_ws.title = "7.3 净资产变动表"
        merged_73_ws.cell(row=1, column=1, value="项目")
        for col_idx, col_name in sorted(_r73_col_map.items()):
            merged_73_ws.cell(row=1, column=col_idx, value=col_name)
        _ws_current = source_wb[current_73]
        _project_col_idx = 1 if (_r73 and _r73['project_col'] == 'A') else 2
        _data_start_row = _r73['data_start_row'] if _r73 else 2
        _row_offset = 0
        for r in range(_data_start_row, _ws_current.max_row + 1):
            _pv = _ws_current.cell(row=r, column=_project_col_idx).value
            if not _pv or str(_pv).strip() in ('项目', ''):
                continue
            merged_73_ws.cell(row=_row_offset + 2, column=_project_col_idx, value=_pv)
            for col_idx in sorted(_r73_col_map.keys()):
                _cv = _ws_current.cell(row=r, column=col_idx).value
                merged_73_ws.cell(row=_row_offset + 2, column=col_idx, value=_cv)
            _row_offset += 1
        _split_row = _row_offset + 2
        merged_73_ws.cell(row=_split_row, column=1, value="分割线")
        merged_73_ws.cell(row=_split_row, column=2, value="上年度")
        _row_offset += 1
        _ws_prior = source_wb[prior_73]
        for r in range(_data_start_row, _ws_prior.max_row + 1):
            _pv = _ws_prior.cell(row=r, column=_project_col_idx).value
            if not _pv or str(_pv).strip() in ('项目', ''):
                continue
            merged_73_ws.cell(row=_row_offset + 2, column=_project_col_idx, value=_pv)
            for col_idx in sorted(_r73_col_map.keys()):
                _cv = _ws_prior.cell(row=r, column=col_idx).value
                merged_73_ws.cell(row=_row_offset + 2, column=col_idx, value=_cv)
            _row_offset += 1
        source_wb.remove(source_wb[current_73])
        source_wb.remove(source_wb[prior_73])
        new_sheet = source_wb.create_sheet(title="7.3 净资产变动表")
        for row in merged_73_ws.iter_rows(min_row=1, values_only=True):
            new_sheet.append(list(row))
    for sn in source_wb.sheetnames:
        if sn in ('7.3 净资产变动表',):
            continue
        for pk, unified in merge_prefix_map.items():
            if sn.startswith(pk + ' ') or sn.startswith(pk + '_'):
                sheet_rename_map[sn] = unified
                break

    for sheet_name in source_wb.sheetnames:
        sheet = source_wb[sheet_name]
        if sheet_name in sheet_rename_map:
            display_name = sheet_rename_map[sheet_name]
        else:
            display_name = sheet_name
        need_merge_ab = (
            ('7.4.7.2' in sheet_name and '交易性金融资产' in sheet_name) or
            ('6.4.7.2' in sheet_name and '交易性金融资产' in sheet_name)
        )
        if need_merge_ab:
            merge_ab_columns(sheet)
        rule = find_extraction_rule(sheet_name, sheet.max_column, rules)
        if rule is None and need_merge_ab:
            for r in rules:
                if r['keyword'] in sheet_name and r['col_count'] == sheet.max_column + 1:
                    rule = {
                        'keyword': r['keyword'],
                        'col_count': sheet.max_column,
                        'project_col': 'A',
                        'data_start_col_idx': r['data_start_col_idx'] - 1,
                        'data_start_row': r['data_start_row'],
                        'col_name_map': {k - 1: v for k, v in r['col_name_map'].items()},
                        'split_col': chr(ord(r['split_col']) - 1) if r.get('split_col') else None,
                        'split_keyword': r.get('split_keyword'),
                    }
                    break
        if rule is None:
            unmatched_sheets.append(f"{sheet_name}(列数={sheet.max_column})")
            continue
        matched_count += 1
        project_col_idx = 1 if rule['project_col'] == 'A' else 2
        data_start_row = rule['data_start_row']
        if rule['col_count'] == 'X':
            col_name_map = build_dynamic_col_name_map(rule, sheet.max_column)
        else:
            col_name_map = rule['col_name_map']
        split_col = rule.get('split_col')
        split_keyword = rule.get('split_keyword')
        if split_col and split_keyword:
            split_col_idx = ord(split_col) - ord('A') + 1
            split_row = None
            for r in range(data_start_row, sheet.max_row + 1):
                v = sheet.cell(row=r, column=split_col_idx).value
                if v and split_keyword in str(v):
                    split_row = r
                    break
            upper_map = {col: f"{name}本年度" for col, name in col_name_map.items()}
            end_row_upper = (split_row - 1) if split_row else sheet.max_row
            total_cells += process_rows_v2(sheet, display_name, project_col_idx, data_start_row, end_row_upper, upper_map, target_sheet, skip_numbering=True, key_prefix=key_prefix, report_year=report_year)
            if split_row:
                lower_map = {col: f"{name}上年度" for col, name in col_name_map.items()}
                total_cells += process_rows_v2(sheet, display_name, project_col_idx, split_row + 1, sheet.max_row, lower_map, target_sheet, skip_numbering=True, key_prefix=key_prefix, report_year=report_year)
        else:
            total_cells += process_rows_v2(sheet, display_name, project_col_idx, data_start_row, sheet.max_row, col_name_map, target_sheet, key_prefix=key_prefix, report_year=report_year)

    # 排序（源 :1642-1667）
    rows_data = [(r[0], r[1] if len(r) > 1 else "") for r in target_sheet.iter_rows(min_row=2, values_only=True) if r[0]]
    sheet_order, col_order, proj_order = {}, {}, {}
    sc, cc, pc = 0, 0, 0
    parsed_keys = {}
    for key, _ in rows_data:
        parts = key.rsplit('_', 2)
        sp, pp, cp = (parts[-3], parts[-2], parts[-1]) if len(parts) >= 3 else (key, '', '')
        parsed_keys[key] = (sp, pp, cp)
        if sp not in sheet_order:
            sheet_order[sp] = sc; sc += 1
        ck = (sp, cp)
        if ck not in col_order:
            col_order[ck] = cc; cc += 1
        pk = (sp, pp)
        if pk not in proj_order:
            proj_order[pk] = pc; pc += 1
    rows_data.sort(key=lambda item: (
        sheet_order.get(parsed_keys[item[0]][0], 999),
        col_order.get((parsed_keys[item[0]][0], parsed_keys[item[0]][2]), 999),
        proj_order.get((parsed_keys[item[0]][0], parsed_keys[item[0]][1]), 999)
    ))
    if target_sheet.max_row > 1:
        target_sheet.delete_rows(2, target_sheet.max_row - 1)
    for key, val in rows_data:
        target_sheet.append([key, val])

    fund_code = ""
    for row in target_sheet.iter_rows(min_row=2, values_only=True):
        if row[0] and "基金主代码" in str(row[0]):
            fund_code = str(row[1]).strip() if row[1] else ""
            break

    data = {key: val for key, val in rows_data}
    return {
        'wb': target_wb,
        'fund_code': fund_code,
        'report_type': '审计报告',
        'unmatched': unmatched_sheets,
        'data': data,
    }
```

- [ ] **Step 6: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_audit_selective.py tests/test_audit_compress.py tests/test_audit_extract.py -v`
Expected: PASS（全部）

- [ ] **Step 7: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/src/fund_extractor/audit/ backend/tests/test_audit_selective.py backend/tests/test_audit_compress.py
git commit -m "feat(audit): 选择性提取 + 压缩汇总（移植 compress_one 审计分支）"
```

---

### Task 3: 服务层 — audit_service（规则加载/存储/持久化/编排）

**Files:**
- Create: `backend/app/services/ufa/audit_service.py`
- Test: `backend/tests/test_audit_service.py`

**Interfaces:**
- Consumes: Task 1/2 库层三函数；`ExtNamingRule`/`ExtElementRule`（`models.py:1140/1114`）；`account_service.latest_extract_run`、`ensure_upload_root`（`app.core.file_safety`）
- Produces（Task 4/5/6 依赖）:
  - `AUDIT_CATEGORY = "审计报告"`
  - `load_audit_naming_rules_from_db(db) -> list[dict]`（源形态 `{'keyword','names'}`）
  - `load_audit_element_rules_from_db(db) -> list[dict]`（源形态要素规则 dict）
  - `store_audit_upload(filename, content) -> str`（`uploads/audit/{uuid}_{原名}`）
  - `persist_audit_fields(db, report, extract_run, data) -> int`（replace 语义）
  - `clear_audit_fields(db, report) -> int`
  - `stage_workbook_path(report_id, stage) -> Path`（`uploads/audit/workbooks/{report_id}/{stage}.xlsx`，Task 6 导出用）
  - `extract_and_persist(db, report, stored_paths) -> dict`

**DB→源形态规则映射（精确）:**
- 命名规则：`{'keyword': '&'.join(row.keywords), 'names': list(row.table_names)}`，过滤 `report_type.strip() == '审计报告'`
- 要素规则：`ds_idx = ord(row.data_start_col.strip().upper()) - ord('A') + 1`（缺省 'B'）；`col_count = int(row.total_cols)` 若 `row.total_cols.strip().isdigit()` 否则 `'X'`；`col_name_map = {ds_idx + i: str(name).strip() for i, name in enumerate(row.column_names or [])}`；`project_col = (row.item_col or 'A').strip().upper()`；`data_start_row = row.item_start_row or 1`；`split_col/split_keyword` 直传

**extract_and_persist 编排（响应形态为 Task 5 契约）:**

```python
{
  "success": True,
  "files": [
    {"filename": str, "fund_full_name": str, "fund_code": str,
     "fund_matched": bool,          # fund_code 与 report.fund.code 是否一致（无 fund_code 时 None）
     "cells": int,                  # 该文件压缩产出的 key 数
     "ambiguous_alerts": list[str],
     "unmatched_sheets": list[str]}
  ],
  "fields_persisted": int,
  "audit_recon": {...} | None,      # Task 4 的 run_audit_reconciliation 返回值（无审计勾稽规则时为 None）
  "audit_recon_error": str | None,
}
```

失败路径：`{"success": False, "message": str, "errors": [...]}` — 无命名规则或无要素规则（"未配置审计报告提取规则"）、无 extract_run（"该报告尚未完成年报提取，请先执行提取"）、所有文件都无表格（"未能从审计报告中提取到表格"）。

report_year 取值：`str(report.period_end.year) if report.period_end else ""`。

同时把三阶段工作簿落盘（Task 6 导出用）：

```python
def _save_stage_workbooks(report_id, per_file):
    """per_file: [{'raw': wb|None, 'selective': wb, 'compress': wb}]。多文件时 sheet 名加 '{i}_' 前缀（截断 31 字符）。"""
```

- [ ] **Step 1: 写失败测试 test_audit_service.py**

```python
"""audit_service：规则加载、持久化 replace 语义、端到端编排。"""
from docx import Document

from app.models.models import ExtElementRule, ExtNamingRule, UFAFieldValue
from app.services.ufa.audit_service import (
    AUDIT_CATEGORY,
    clear_audit_fields,
    extract_and_persist,
    load_audit_element_rules_from_db,
    load_audit_naming_rules_from_db,
    stage_workbook_path,
)
from tests.test_accounting_recon import _seed_report_run  # 若不存在则按下文自建 fixture


def _make_audit_docx(path):
    doc = Document()
    doc.add_paragraph("进取一号私募证券投资基金")
    t = doc.add_table(rows=3, cols=3)
    rows = [["项目", "本年度", "上年度"], ["基金主代码", "018456", "018456"], ["货币资金", "1,000", "900"]]
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            t.cell(r, c).text = val
    doc.save(str(path))
    return str(path)


def _seed_rules(db):
    db.add(ExtNamingRule(report_type="审计报告", keywords=["资产负债表", "货币资金"], table_names=["7.1 资产负债表"]))
    db.add(ExtElementRule(
        report_type="审计报告", table_name="7.1 资产负债表", total_cols="3",
        item_col="A", data_start_col="B", item_start_row=2,
        column_names=["本年度", "上年度"], split_col=None, split_keyword=None,
    ))
    db.commit()


class TestRuleLoading:
    def test_naming_rules_source_shape(self, db):
        _seed_rules(db)
        rules = load_audit_naming_rules_from_db(db)
        assert rules == [{"keyword": "资产负债表&货币资金", "names": ["7.1 资产负债表"]}]

    def test_element_rules_source_shape(self, db):
        _seed_rules(db)
        rules = load_audit_element_rules_from_db(db)
        assert rules == [{
            "keyword": "7.1 资产负债表", "col_count": 3, "project_col": "A",
            "data_start_col_idx": 2, "data_start_row": 2,
            "col_name_map": {2: "本年度", 3: "上年度"},
            "split_col": None, "split_keyword": None,
        }]

    def test_other_report_types_excluded(self, db):
        db.add(ExtNamingRule(report_type="年报", keywords=["x"], table_names=["y"]))
        db.commit()
        assert load_audit_naming_rules_from_db(db) == []


class TestExtractAndPersist:
    def test_end_to_end(self, db, tmp_path):
        _seed_rules(db)
        report, run = _make_report_with_run(db)  # 见下方辅助
        path = _make_audit_docx(tmp_path / "audit.docx")

        result = extract_and_persist(db, report, [path])
        assert result["success"] is True
        assert result["files"][0]["fund_full_name"] == "进取一号私募证券投资基金"
        assert result["files"][0]["fund_code"] == "018456"
        assert result["fields_persisted"] == 6

        rows = db.query(UFAFieldValue).filter_by(category=AUDIT_CATEGORY).all()
        assert len(rows) == 6
        keys = {r.ufa_address for r in rows}
        assert "审计报告_7.1 资产负债表_货币资金_本年度" in keys
        # 阶段工作簿已落盘
        assert stage_workbook_path(report.id, "compress").is_file()

    def test_replace_semantics(self, db, tmp_path):
        _seed_rules(db)
        report, run = _make_report_with_run(db)
        path = _make_audit_docx(tmp_path / "audit.docx")
        extract_and_persist(db, report, [path])
        result = extract_and_persist(db, report, [path])
        assert result["fields_persisted"] == 6
        assert db.query(UFAFieldValue).filter_by(category=AUDIT_CATEGORY).count() == 6

    def test_no_rules_fails(self, db, tmp_path):
        report, run = _make_report_with_run(db)
        path = _make_audit_docx(tmp_path / "audit.docx")
        result = extract_and_persist(db, report, [path])
        assert result["success"] is False and "未配置" in result["message"]

    def test_clear(self, db, tmp_path):
        _seed_rules(db)
        report, run = _make_report_with_run(db)
        path = _make_audit_docx(tmp_path / "audit.docx")
        extract_and_persist(db, report, [path])
        assert clear_audit_fields(db, report) == 6
        assert db.query(UFAFieldValue).filter_by(category=AUDIT_CATEGORY).count() == 0
```

辅助（放在测试文件顶部，模式照抄 `test_accounting_recon.py:19-39`，基金 code 用 "018456" 以便 fund_matched 断言）：

```python
import uuid
from datetime import date

from app.models.models import Fund, Report, UFAExtractionRun


def _make_report_with_run(db):
    fund = Fund(code="018456", name="进取一号", type="私募证券")
    db.add(fund)
    db.flush()
    report = Report(
        fund_id=fund.id, report_type="annual", period_end=date(2024, 12, 31),
        version="初稿", file_url="reports/test.docx", status="待审核",
    )
    db.add(report)
    db.flush()
    run = UFAExtractionRun(
        report_id=report.id, fund_code=fund.code, report_type="年报",
        period="2024-12-31", source_file="reports/test.docx", status="success",
    )
    db.add(run)
    db.commit()
    return report, run
```

注意：按依赖顺序 Task 4 先于本任务完成，`app/services/ufa/audit_recon.py` 已存在。本任务在 `extract_and_persist` 里以**惰性 import + try/except** 接入 `run_audit_reconciliation`（镜像 `account_service.py:130,148-154`：勾稽异常不阻断上传，记 `audit_recon_error`）。本任务测试时 DB 无审计勾稽规则，`run_audit_reconciliation` 返回 None（Task 4 已保证无规则返回 None）。

- [ ] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_audit_service.py -v`
Expected: FAIL（`ModuleNotFoundError: app.services.ufa.audit_service`）

- [ ] **Step 3: 实现 audit_service.py**

镜像 `account_service.py` 结构。要点：
- 顶部 `ensure_fund_extractor_path()` 后 `from fund_extractor.audit import compress_audit_one, extract_audit_one, selective_audit_one`（E402 noqa，同 account_service.py:16-20）
- 规则加载两函数按「DB→源形态规则映射」精确实现
- `store_audit_upload`：把 `account` 子目录换成 `audit`
- `persist_audit_fields`/`clear_audit_fields`：`ACCOUNT_CATEGORY` 换成 `AUDIT_CATEGORY`，其余逐行镜像 `account_service.py:69-121`
- `extract_and_persist(db, report, stored_paths)`：

```python
def extract_and_persist(db: Session, report: Report, stored_paths: list[str]) -> dict:
    """三阶段提取 → 合并 data → 持久化 → 审计勾稽。返回上传响应 dict。"""
    from app.services.ufa.audit_recon import run_audit_reconciliation

    naming_rules = load_audit_naming_rules_from_db(db)
    element_rules = load_audit_element_rules_from_db(db)
    if not naming_rules or not element_rules:
        return {"success": False, "message": "未配置审计报告提取规则", "errors": ["未配置审计报告提取规则"]}

    extract_run = latest_extract_run(db, report.id)
    if extract_run is None:
        return {"success": False, "message": "该报告尚未完成年报提取，请先执行提取", "errors": ["no_extract_run"]}

    report_year = str(report.period_end.year) if report.period_end else ""
    fund_code_expected = (report.fund.code if report.fund else "") or ""

    files_out = []
    per_file_wbs = []
    merged_data: dict = {}
    for path in stored_paths:
        raw_wb, fund_full_name = extract_audit_one(path)
        if raw_wb is None:
            files_out.append({
                "filename": Path(path).name, "fund_full_name": "", "fund_code": "",
                "fund_matched": None, "cells": 0,
                "ambiguous_alerts": [], "unmatched_sheets": ["未能从文件中提取到表格"],
            })
            continue
        selective_wb, alerts = selective_audit_one(raw_wb, naming_rules)
        compressed = compress_audit_one(selective_wb, element_rules, report_year=report_year)
        merged_data.update(compressed["data"])
        per_file_wbs.append({"raw": raw_wb, "selective": selective_wb, "compress": compressed["wb"]})
        fund_code = compressed["fund_code"]
        files_out.append({
            "filename": Path(path).name,
            "fund_full_name": fund_full_name,
            "fund_code": fund_code,
            "fund_matched": (fund_code == fund_code_expected) if fund_code else None,
            "cells": len(compressed["data"]),
            "ambiguous_alerts": alerts,
            "unmatched_sheets": compressed["unmatched"],
        })

    if not merged_data:
        return {"success": False, "message": "未能从审计报告中提取到表格", "errors": ["no_tables"], "files": files_out}

    persisted = persist_audit_fields(db, report, extract_run, merged_data)
    _save_stage_workbooks(report.id, per_file_wbs)

    try:
        recon = run_audit_reconciliation(db, report, extract_run)
        recon_error = None
    except Exception as exc:
        logger.exception("审计勾稽执行失败: report_id=%s", report.id)
        recon = None
        recon_error = str(exc)

    return {
        "success": True,
        "files": files_out,
        "fields_persisted": persisted,
        "audit_recon": recon,
        "audit_recon_error": recon_error,
    }
```

`_save_stage_workbooks` 完整实现：

```python
def stage_workbook_path(report_id, stage: str) -> Path:
    return ensure_upload_root() / "audit" / "workbooks" / str(report_id) / f"{stage}.xlsx"


def _save_stage_workbooks(report_id, per_file: list[dict]) -> None:
    """把三阶段工作簿各合并为一个 xlsx 落盘，供导出端点直接读取。"""
    from openpyxl import Workbook

    stage_dir = ensure_upload_root() / "audit" / "workbooks" / str(report_id)
    stage_dir.mkdir(parents=True, exist_ok=True)
    multi = len(per_file) > 1
    for stage in ("raw", "selective", "compress"):
        out = Workbook()
        out.remove(out.active)
        for i, item in enumerate(per_file, 1):
            wb = item.get(stage)
            if wb is None:
                continue
            for sn in wb.sheetnames:
                title = f"{i}_{sn}" if multi else sn
                new_sheet = out.create_sheet(title=title[:31])
                for row in wb[sn].iter_rows(values_only=True):
                    new_sheet.append(list(row))
        if out.sheetnames:
            out.save(stage_dir / f"{stage}.xlsx")
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_audit_service.py -v`
Expected: PASS（需 Task 4 的 `audit_recon.py` 已存在——按依赖顺序 Task 4 先于本任务执行）

- [ ] **Step 5: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/app/services/ufa/audit_service.py backend/tests/test_audit_service.py
git commit -m "feat(audit): 审计报告服务层 — 规则加载/持久化/三阶段编排"
```

---

### Task 4: 审计勾稽打通 — audit_recon + scope 映射

**Files:**
- Create: `backend/app/services/ufa/audit_recon.py`
- Modify: `backend/app/services/ufa/issue_presentation.py:20-24`（`RECON_SCOPE_SHEETS` 加一行）
- Test: `backend/tests/test_audit_recon.py`

**Interfaces:**
- Consumes: `rules_manager.get_reconciliation_rules("audit")`、`ReconciliationEngine`（镜像 `accounting_recon.py`）
- Produces: `run_audit_reconciliation(db, report, extract_run) -> dict | None`（与 `run_accounting_reconciliation` 同返回形态）

- [ ] **Step 1: 写失败测试 test_audit_recon.py**

```python
"""审计报告勾稽：scope="audit"，复用 ReconAuditReportRule。"""
from app.models.models import ReconAuditReportRule, UFAFieldValue, UFAReconciliationResult, UFAReconciliationRun
from app.services.ufa.audit_recon import run_audit_reconciliation
from app.services.ufa.audit_service import AUDIT_CATEGORY
from tests.test_audit_service import _make_report_with_run


def _seed_audit_fields(db, report, run):
    for key, raw, num in [
        ("审计报告_7.1 资产负债表_货币资金_本年度", "1000", 1000.0),
        ("7.1 资产负债表_货币资金_本年度", "1000", 1000.0),
    ]:
        db.add(UFAFieldValue(
            run_id=run.id, report_id=report.id, category=AUDIT_CATEGORY if key.startswith("审计报告_") else "年报",
            ufa_address=key, label=key, raw_value=raw, numeric_value=num,
        ))
    db.commit()


class TestRunAuditReconciliation:
    def test_pass_and_store_scope(self, db):
        report, run = _make_report_with_run(db)
        _seed_audit_fields(db, report, run)
        db.add(ReconAuditReportRule(
            rule_no="S-001",
            formula="审计报告_7.1 资产负债表_货币资金_本年度 = 7.1 资产负债表_货币资金_本年度",
        ))
        db.commit()

        summary = run_audit_reconciliation(db, report, run)
        assert summary is not None
        assert summary["rules_total"] == 1 and summary["rules_passed"] == 1

        recon_run = db.query(UFAReconciliationRun).filter_by(extract_run_id=run.id, scope="audit").one()
        result = db.query(UFAReconciliationResult).filter_by(run_id=recon_run.id).one()
        assert result.status == "pass"

    def test_mismatch_fails(self, db):
        report, run = _make_report_with_run(db)
        db.add(UFAFieldValue(run_id=run.id, report_id=report.id, category=AUDIT_CATEGORY,
                             ufa_address="审计报告_7.1 资产负债表_货币资金_本年度", label="x", raw_value="1000", numeric_value=1000.0))
        db.add(UFAFieldValue(run_id=run.id, report_id=report.id, category="年报",
                             ufa_address="7.1 资产负债表_货币资金_本年度", label="x", raw_value="999", numeric_value=999.0))
        db.add(ReconAuditReportRule(rule_no="S-002", formula="审计报告_7.1 资产负债表_货币资金_本年度 = 7.1 资产负债表_货币资金_本年度"))
        db.commit()

        summary = run_audit_reconciliation(db, report, run)
        assert summary["rules_failed"] == 1

    def test_no_fields_returns_none(self, db):
        report, run = _make_report_with_run(db)
        assert run_audit_reconciliation(db, report, run) is None

    def test_no_rules_returns_none(self, db):
        report, run = _make_report_with_run(db)
        _seed_audit_fields(db, report, run)
        assert run_audit_reconciliation(db, report, run) is None

    def test_replace_semantics(self, db):
        report, run = _make_report_with_run(db)
        _seed_audit_fields(db, report, run)
        db.add(ReconAuditReportRule(rule_no="S-003", formula="审计报告_7.1 资产负债表_货币资金_本年度 = 7.1 资产负债表_货币资金_本年度"))
        db.commit()
        run_audit_reconciliation(db, report, run)
        run_audit_reconciliation(db, report, run)
        assert db.query(UFAReconciliationRun).filter_by(extract_run_id=run.id, scope="audit").count() == 1
```

注意：`rules_manager` 单例缓存规则快照；测试间若规则表变化需触发重载。镜像既有测试的做法——查 `test_accounting_recon.py` 如何处理（若有 `get_ufa_rules_manager().reload()` 或 reset fixture，照抄；若无，在 `_seed` 后调用 `get_ufa_rules_manager().reload()`——以实现时既有代码为准）。

- [ ] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_audit_recon.py -v`
Expected: FAIL（`ModuleNotFoundError: app.services.ufa.audit_recon`）

- [ ] **Step 3: 实现**

`backend/app/services/ufa/audit_recon.py` — 逐行镜像 `accounting_recon.py`，差异仅三处：`ACCOUNT_CATEGORY`→`AUDIT_CATEGORY`（import 自 audit_service）、`"accounting"`→`"audit"`（rules 获取、旧运行删除、reconcile_run scope）、docstring。

`backend/app/services/ufa/issue_presentation.py` 的 `RECON_SCOPE_SHEETS`（:20-24）改为：

```python
RECON_SCOPE_SHEETS = {
    "current": "当期勾稽",
    "cross": "跨期勾稽",
    "accounting": "账务数据勾稽",
    "audit": "审计报告勾稽",
}
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_audit_recon.py tests/test_audit_service.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/app/services/ufa/audit_recon.py backend/app/services/ufa/issue_presentation.py backend/tests/test_audit_recon.py
git commit -m "feat(audit): 审计报告勾稽打通（scope=audit）"
```

---

### Task 5: 路由 — 上传/查询/清空 + main.py 注册

**Files:**
- Create: `backend/app/routers/audit_data.py`
- Modify: `backend/app/main.py`（:18-19 import 区与 :172-173 注册区，镜像 account_data）
- Test: `backend/tests/test_audit_data_api.py`

**Interfaces:**
- Consumes: Task 3 的 `extract_and_persist`/`clear_audit_fields`/`store_audit_upload`/`AUDIT_CATEGORY`，`account_service.latest_extract_run`
- Produces（前端 Task 7 契约）:
  - `POST /api/reports/{report_id}/audit-files`（multipart `files`，仅 `.docx`）→ Task 3 响应 dict + `stored_files: int`
  - `GET /api/reports/{report_id}/audit-fields` → `{"fields": [{"key", "raw_value", "numeric_value"}], "count": int}`
  - `DELETE /api/reports/{report_id}/audit-fields` → `{"success": true, "deleted": int}`
  - 错误：404 报告不存在；409 无提取运行；400 非 .docx；422 提取失败（`detail`=message）

- [ ] **Step 1: 写失败测试 test_audit_data_api.py**

镜像 `backend/tests/test_account_data_api.py` 的结构（先读该文件照抄其 client/db fixture 用法），用例：

```python
"""audit_data 路由测试。fixture/客户端用法镜像 test_account_data_api.py。"""
import io

from docx import Document

from app.models.models import ExtElementRule, ExtNamingRule
from tests.test_audit_service import _make_report_with_run


def _docx_bytes():
    doc = Document()
    doc.add_paragraph("进取一号私募证券投资基金")
    t = doc.add_table(rows=3, cols=3)
    rows = [["项目", "本年度", "上年度"], ["基金主代码", "018456", "018456"], ["货币资金", "1,000", "900"]]
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            t.cell(r, c).text = val
    buf = io.BytesIO()
    doc.save(buf)
    buf.seek(0)
    return buf.read()


def _seed_rules(db):
    db.add(ExtNamingRule(report_type="审计报告", keywords=["货币资金"], table_names=["7.1 资产负债表"]))
    db.add(ExtElementRule(report_type="审计报告", table_name="7.1 资产负债表", total_cols="3",
                          item_col="A", data_start_col="B", item_start_row=2,
                          column_names=["本年度", "上年度"], split_col=None, split_keyword=None))
    db.commit()


def test_upload_success(client, db, auth_headers):  # fixture 名以 test_account_data_api.py 为准
    _seed_rules(db)
    report, run = _make_report_with_run(db)
    res = client.post(f"/api/reports/{report.id}/audit-files",
                      files=[("files", ("audit.docx", _docx_bytes(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document"))],
                      headers=auth_headers)
    assert res.status_code == 200
    body = res.json()
    assert body["success"] is True and body["fields_persisted"] == 6
    assert body["files"][0]["fund_matched"] is True
    assert body["audit_recon"] is None  # 无审计勾稽规则 → None


def test_upload_report_not_found(client, auth_headers):
    import uuid
    res = client.post(f"/api/reports/{uuid.uuid4()}/audit-files",
                      files=[("files", ("a.docx", _docx_bytes(), "application/octet-stream"))],
                      headers=auth_headers)
    assert res.status_code == 404


def test_upload_no_extract_run_409(client, db, auth_headers):
    _seed_rules(db)
    fund_report, _run = _make_report_with_run(db)
    # 删掉 run 模拟无提取
    from app.models.models import UFAExtractionRun
    db.query(UFAExtractionRun).delete()
    db.commit()
    res = client.post(f"/api/reports/{fund_report.id}/audit-files",
                      files=[("files", ("a.docx", _docx_bytes(), "application/octet-stream"))],
                      headers=auth_headers)
    assert res.status_code == 409


def test_upload_wrong_ext_400(client, db, auth_headers):
    report, run = _make_report_with_run(db)
    res = client.post(f"/api/reports/{report.id}/audit-files",
                      files=[("files", ("a.xlsx", b"xx", "application/octet-stream"))],
                      headers=auth_headers)
    assert res.status_code == 400


def test_fields_list_and_clear(client, db, auth_headers):
    _seed_rules(db)
    report, run = _make_report_with_run(db)
    client.post(f"/api/reports/{report.id}/audit-files",
                files=[("files", ("audit.docx", _docx_bytes(), "application/octet-stream"))],
                headers=auth_headers)
    res = client.get(f"/api/reports/{report.id}/audit-fields", headers=auth_headers)
    assert res.status_code == 200 and res.json()["count"] == 6
    assert any(f["key"] == "审计报告_7.1 资产负债表_货币资金_本年度" for f in res.json()["fields"])

    res = client.delete(f"/api/reports/{report.id}/audit-fields", headers=auth_headers)
    assert res.json()["deleted"] == 6
    res = client.get(f"/api/reports/{report.id}/audit-fields", headers=auth_headers)
    assert res.json()["count"] == 0
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_audit_data_api.py -v`
Expected: FAIL（404 路由未注册）

- [ ] **Step 3: 实现 audit_data.py 并注册**

`backend/app/routers/audit_data.py` — 逐行镜像 `account_data.py`：`_ALLOWED_EXT = {"docx"}`；import 换 `audit_service` 四件 + `AUDIT_CATEGORY`；路径 `audit-files`/`audit-fields`；其余（404/409/400/422、响应组装 `result["stored_files"] = len(stored)`）保持一致。

`backend/app/main.py`：
- import 区（:18-19 附近）加 `from .routers import audit_data`
- 注册区（:173 之后）加：

```python
app.include_router(audit_data.router, prefix="/api", tags=["审计报告数据"])
```

- [ ] **Step 4: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_audit_data_api.py -v`
Expected: PASS（5 例）

- [ ] **Step 5: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/app/routers/audit_data.py backend/app/main.py backend/tests/test_audit_data_api.py
git commit -m "feat(audit): 审计报告上传/查询/清空路由"
```

---

### Task 6: 导出端点 — 字段导出 + 三阶段工作簿导出

**Files:**
- Modify: `backend/app/routers/audit_data.py`
- Test: `backend/tests/test_audit_export_api.py`

**Interfaces:**
- Consumes: `_export_response`（`app/routers/reconciliation.py:367`）；`stage_workbook_path`（Task 3）
- Produces（前端 Task 7 契约）:
  - `GET /api/reports/{report_id}/audit-fields/export?format=csv|xlsx` — headers `["UFA地址", "原始值", "数值"]`，文件名 `审计数据_{report_type}_{period_end}`
  - `GET /api/reports/{report_id}/audit-extract/export?stage=raw|selective|compress` — 直接流式返回 Task 3 落盘的 xlsx；文件不存在 → 404 "该报告暂无{stage}阶段导出，请先上传审计报告"

- [ ] **Step 1: 写失败测试 test_audit_export_api.py**

```python
"""审计导出端点测试。fixture 用法镜像 test_audit_data_api.py。"""
import io

import openpyxl
from docx import Document

from app.models.models import ExtElementRule, ExtNamingRule
from tests.test_audit_service import _make_report_with_run

# _docx_bytes / _seed_rules 从 test_audit_data_api 复用导入：
from tests.test_audit_data_api import _docx_bytes, _seed_rules


def _upload(client, db, headers):
    _seed_rules(db)
    report, run = _make_report_with_run(db)
    client.post(f"/api/reports/{report.id}/audit-files",
                files=[("files", ("audit.docx", _docx_bytes(), "application/octet-stream"))],
                headers=headers)
    return report


def test_fields_export_xlsx(client, db, auth_headers):
    report = _upload(client, db, auth_headers)
    res = client.get(f"/api/reports/{report.id}/audit-fields/export?format=xlsx", headers=auth_headers)
    assert res.status_code == 200
    wb = openpyxl.load_workbook(io.BytesIO(res.content))
    rows = list(wb.active.iter_rows(values_only=True))
    assert rows[0] == ("UFA地址", "原始值", "数值")
    keys = {r[0] for r in rows[1:]}
    assert "审计报告_7.1 资产负债表_货币资金_本年度" in keys


def test_fields_export_csv(client, db, auth_headers):
    report = _upload(client, db, auth_headers)
    res = client.get(f"/api/reports/{report.id}/audit-fields/export?format=csv", headers=auth_headers)
    assert res.status_code == 200
    assert "审计报告_7.1 资产负债表_货币资金_本年度" in res.content.decode("utf-8-sig")


def test_stage_export(client, db, auth_headers):
    report = _upload(client, db, auth_headers)
    for stage in ("raw", "selective", "compress"):
        res = client.get(f"/api/reports/{report.id}/audit-extract/export?stage={stage}", headers=auth_headers)
        assert res.status_code == 200, stage
        wb = openpyxl.load_workbook(io.BytesIO(res.content))
        assert wb.sheetnames
    # compress 含汇总 sheet 与提取 key
    res = client.get(f"/api/reports/{report.id}/audit-extract/export?stage=compress", headers=auth_headers)
    wb = openpyxl.load_workbook(io.BytesIO(res.content))
    keys = {r[0] for r in wb["汇总"].iter_rows(values_only=True)}
    assert "审计报告_7.1 资产负债表_货币资金_本年度" in keys


def test_stage_export_404_before_upload(client, db, auth_headers):
    report, run = _make_report_with_run(db)
    res = client.get(f"/api/reports/{report.id}/audit-extract/export?stage=raw", headers=auth_headers)
    assert res.status_code == 404


def test_stage_export_bad_stage_422(client, db, auth_headers):
    report, run = _make_report_with_run(db)
    res = client.get(f"/api/reports/{report.id}/audit-extract/export?stage=bogus", headers=auth_headers)
    assert res.status_code == 422
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_audit_export_api.py -v`
Expected: FAIL（404）

- [ ] **Step 3: 实现（追加到 audit_data.py）**

```python
import uuid as _uuid  # 若文件尚未 import uuid
from typing import Literal

from fastapi import Query
from fastapi.responses import FileResponse

from .reconciliation import _export_response
from ..services.ufa.audit_service import stage_workbook_path


@router.get("/reports/{report_id}/audit-fields/export")
def export_audit_fields(
    report_id: str,
    format: Literal["csv", "xlsx"] = Query("xlsx"),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    report = db.query(Report).filter(Report.id == report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    rows = (
        db.query(UFAFieldValue)
        .join(UFAExtractionRun, UFAFieldValue.run_id == UFAExtractionRun.id)
        .filter(UFAExtractionRun.report_id == report.id, UFAFieldValue.category == AUDIT_CATEGORY)
        .order_by(UFAFieldValue.ufa_address)
        .all()
    )
    headers = ["UFA地址", "原始值", "数值"]
    data = [
        [r.ufa_address, r.raw_value, float(r.numeric_value) if r.numeric_value is not None else None]
        for r in rows
    ]
    filename = f"审计数据_{report.report_type}_{report.period_end}"
    return _export_response(filename, headers, data, format)


@router.get("/reports/{report_id}/audit-extract/export")
def export_audit_stage(
    report_id: str,
    stage: Literal["raw", "selective", "compress"] = Query(...),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    report = db.query(Report).filter(Report.id == report_id).first()
    if report is None:
        raise HTTPException(status_code=404, detail="报告不存在")
    path = stage_workbook_path(report.id, stage)
    if not path.is_file():
        raise HTTPException(status_code=404, detail=f"该报告暂无{stage}阶段导出，请先上传审计报告")
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        filename=f"审计报告_{stage}_{report.report_type}_{report.period_end}.xlsx",
    )
```

`get_current_user` import 自 `..core.security`（若 audit_data.py 当前只 import 了 `require_role`，补上）。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_audit_export_api.py tests/test_audit_data_api.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/app/routers/audit_data.py backend/tests/test_audit_export_api.py
git commit -m "feat(audit): 审计字段/三阶段工作簿导出端点"
```

---

### Task 7: 前端 — 报告页审计报告上传入口 + 导出

**Files:**
- Create: `frontend/src/api/auditData.ts`
- Modify: `frontend/src/views/ReportsView.vue`（行操作区加按钮 + 上传弹窗，镜像 G2 账务数据弹窗）

**Interfaces:**
- Consumes: Task 5/6 的 HTTP 接口
- Produces:
  - `uploadAuditFiles(reportId, files): Promise<AuditUploadResult>`
  - `listAuditFields(reportId): Promise<{ fields: AuditField[]; count: number }>`
  - `clearAuditFields(reportId): Promise<{ success: boolean; deleted: number }>`
  - `downloadAuditExport(reportId, kind: 'fields' | 'raw' | 'selective' | 'compress'): Promise<void>`

- [ ] **Step 1: 新建 api 模块（完整文件）**

```typescript
/**
 * 审计报告上传/查询/清空/导出接口
 * 对接后端 /api/reports/{id}/audit-files|audit-fields|audit-fields/export|audit-extract/export
 */
import client from './client'

export interface AuditReconSummary {
  recon_run_id: string
  rules_total: number
  rules_passed: number
  rules_failed: number
  rules_skipped: number
}

export interface AuditFileResult {
  filename: string
  fund_full_name: string
  fund_code: string
  fund_matched: boolean | null
  cells: number
  ambiguous_alerts: string[]
  unmatched_sheets: string[]
}

export interface AuditUploadResult {
  success: boolean
  stored_files: number
  files: AuditFileResult[]
  fields_persisted: number
  audit_recon: AuditReconSummary | null
  audit_recon_error: string | null
}

export interface AuditField {
  key: string
  raw_value: string
  numeric_value: number | null
}

export async function uploadAuditFiles(reportId: string, files: File[]): Promise<AuditUploadResult> {
  const formData = new FormData()
  for (const f of files) formData.append('files', f)
  const res = await client.post(`/reports/${reportId}/audit-files`, formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 300000,
  })
  return res.data
}

export async function listAuditFields(reportId: string): Promise<{ fields: AuditField[]; count: number }> {
  const res = await client.get(`/reports/${reportId}/audit-fields`)
  return res.data
}

export async function clearAuditFields(reportId: string): Promise<{ success: boolean; deleted: number }> {
  const res = await client.delete(`/reports/${reportId}/audit-fields`)
  return res.data
}

async function downloadBlob(url: string, fallbackName: string): Promise<void> {
  const res = await client.get(url, { responseType: 'blob' })
  const disposition: string = res.headers['content-disposition'] || ''
  const match = disposition.match(/filename\*=UTF-8''([^;]+)/) || disposition.match(/filename="?([^";]+)"?/)
  const name = match ? decodeURIComponent(match[1]) : fallbackName
  const blobUrl = URL.createObjectURL(res.data)
  const a = document.createElement('a')
  a.href = blobUrl
  a.download = name
  a.click()
  URL.revokeObjectURL(blobUrl)
}

export type AuditExportKind = 'fields' | 'raw' | 'selective' | 'compress'

export async function downloadAuditExport(reportId: string, kind: AuditExportKind): Promise<void> {
  if (kind === 'fields') {
    await downloadBlob(`/reports/${reportId}/audit-fields/export?format=xlsx`, '审计数据.xlsx')
  } else {
    await downloadBlob(`/reports/${reportId}/audit-extract/export?stage=${kind}`, `审计报告_${kind}.xlsx`)
  }
}
```

- [ ] **Step 2: ReportsView.vue 加入口与弹窗**

先读该文件现有「账务数据」弹窗实现（G2 落地版，grep `openAccountModal`/`showAccountModal`），逐块镜像为审计版本，差异点：
- 按钮文案「审计报告」，`accept=".docx"`（去掉 multiple？保留 multiple，后端支持多文件）
- 状态/函数命名 `showAuditModal`/`auditReport`/`auditFiles`/`auditFields`/`auditUploading`/`openAuditModal`/`onAuditFilesChange`/`doUploadAudit`/`doClearAudit`
- 上传成功 toast：`提取 ${result.fields_persisted} 个审计字段` +（有 recon 时）`；审计勾稽 ${recon.rules_passed}/${recon.rules_total} 通过`
- 额外展示每个文件的 `ambiguous_alerts`/`unmatched_sheets`（黄色提示列表）与 `fund_matched === false` 的红色警告「基金代码与报告不一致」
- 弹窗底部加四个导出行按钮：「导出字段」「原始表格」「选择性提取」「压缩汇总」，点击调 `downloadAuditExport(auditReport.value.id, kind)`，catch 里 toast 后端 detail（404 = 尚未上传）

模板（在账务弹窗之后追加，类名复用）：

```html
<div v-if="showAuditModal" class="modal-overlay" @click.self="showAuditModal = false">
  <div class="modal">
    <div class="modal-header">🧾 审计报告 — {{ auditReport?.fund_name || auditReport?.fund_code }}</div>
    <div class="modal-body">
      <input type="file" multiple accept=".docx" @change="onAuditFilesChange" />
      <button class="btn btn-primary" :disabled="auditUploading || auditFiles.length === 0" @click="doUploadAudit">
        {{ auditUploading ? '上传中…' : '上传并提取' }}
      </button>
      <button class="btn" :disabled="auditFields.length === 0" @click="doClearAudit">清空</button>
      <div class="audit-export-row">
        <button class="btn btn-sm" @click="doDownloadAudit('fields')">导出字段</button>
        <button class="btn btn-sm" @click="doDownloadAudit('raw')">原始表格</button>
        <button class="btn btn-sm" @click="doDownloadAudit('selective')">选择性提取</button>
        <button class="btn btn-sm" @click="doDownloadAudit('compress')">压缩汇总</button>
      </div>
      <div v-for="f in auditFileResults" :key="f.filename" class="audit-file-result">
        <p v-if="f.fund_matched === false" class="audit-warn">⚠️ {{ f.filename }}：基金代码 {{ f.fund_code }} 与报告不一致</p>
        <p v-for="a in f.ambiguous_alerts" :key="a" class="audit-warn">⚠️ {{ a }}</p>
        <p v-for="u in f.unmatched_sheets" :key="u" class="audit-warn">未匹配表格：{{ u }}</p>
      </div>
      <p class="audit-field-count">已提取 {{ auditFields.length }} 个审计字段</p>
      <table v-if="auditFields.length" class="data-table">
        <thead><tr><th>字段</th><th>值</th></tr></thead>
        <tbody>
          <tr v-for="f in auditFields" :key="f.key">
            <td>{{ f.key }}</td>
            <td>{{ f.raw_value }}</td>
          </tr>
        </tbody>
      </table>
    </div>
  </div>
</div>
```

`.audit-warn` 样式：`color: #9A3412; font-size: 12px; margin: 4px 0;`（沿用全局 tag-warning 色系）；`.audit-export-row { display: flex; gap: 8px; margin: 8px 0; }`。

- [ ] **Step 3: 验证**

```bash
cd frontend && npx vue-tsc --noEmit 2>&1 | head -20 && npm run build 2>&1 | tail -5
```

人工链路验证：报告行「审计报告」→ 上传审计 docx → 看到字段数与勾稽通过数 → 审核工作台出现 scope=audit 的核对结果 → 四个导出按钮各下载一次 → 「清空」后字段消失。

- [ ] **Step 4: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add frontend/src/api/auditData.ts frontend/src/views/ReportsView.vue
git commit -m "feat(audit): 报告页审计报告上传/查看/清空/导出入口"
```

---

### Task 8: L3 黄金基准 + 文档收尾

**Files:**
- Test: `backend/tests/test_audit_extraction_golden.py`
- Modify: `docs/migration/P0_功能对齐矩阵.md`（G1 行标记完成，格式照抄 G2 行）

**Interfaces:**
- Consumes: Task 1/2 库层三函数（纯库层测试，不触 DB）

**Golden 用例设计（合成 docx，断言 `compress` 的 `data` 逐字段相等）:**

| # | 场景 | docx 内容 | 规则 | 断言要点 |
|---|------|-----------|------|----------|
| 1 | 基础提取 | 7.1 资产负债表（基金主代码行 + 2 数据行） | 命名 1 条 + 要素 1 条（col_count=3） | data 全等；fund_code；alerts==[] |
| 2 | 分割表本年度/上年度 | 7.2 利润表含「上年度」分割行 | split_col=A/split_keyword=上年度 | 列名带本年度/上年度后缀 |
| 3 | 7.3 本期/上期合并 | 两张 7.3 子表 | col_count=2 + split 规则 | 合并后本年度/上年度两批 key |
| 4 | 命名歧义告警 | 3 张同关键词表，只配 1 个名 | 命名 1 条 | ambiguous_alerts 命中且只提取 1 张 |
| 5 | 未匹配 sheet | 含一张无规则表 | — | unmatched 含 `表名(列数=N)` |

- [ ] **Step 1: 写测试 test_audit_extraction_golden.py**

结构镜像 `test_account_extraction_golden.py`（`GOLDEN_CASES` 列表 + 循环断言）。每个 case：

```python
"""审计报告提取 L3 黄金基准 — 合成 docx 端到端（extract→selective→compress）。"""
from docx import Document

from fund_extractor.audit import compress_audit_one, extract_audit_one, selective_audit_one


def _build_docx(path, paragraphs, tables):
    doc = Document()
    for p in paragraphs:
        doc.add_paragraph(p)
    for table_rows in tables:
        t = doc.add_table(rows=len(table_rows), cols=len(table_rows[0]))
        for r, row in enumerate(table_rows):
            for c, val in enumerate(row):
                t.cell(r, c).text = val
    doc.save(str(path))
    return str(path)


def _run_pipeline(path, naming_rules, element_rules, report_year="2024"):
    raw_wb, fund_full_name = extract_audit_one(path)
    assert raw_wb is not None
    selective_wb, alerts = selective_audit_one(raw_wb, naming_rules)
    out = compress_audit_one(selective_wb, element_rules, report_year=report_year)
    return fund_full_name, alerts, out


# case 1 示例（其余 4 个 case 按上表同样模式展开，期望值由源语义手工推导）：
NAMING_71 = [{"keyword": "资产负债表&货币资金", "names": ["7.1 资产负债表"]}]
ELEMENT_71 = [{
    "keyword": "7.1 资产负债表", "col_count": 3, "project_col": "A",
    "data_start_col_idx": 2, "data_start_row": 2,
    "col_name_map": {2: "本年度", 3: "上年度"}, "split_col": None, "split_keyword": None,
}]


def test_golden_basic(tmp_path):
    path = _build_docx(
        tmp_path / "audit.docx",
        ["进取一号私募证券投资基金"],
        [[["项目", "本年度", "上年度"],
          ["基金主代码", "018456", "018456"],
          ["货币资金", "1,000.5", "900"],
          ["结算备付金", "50", "40"]]],
    )
    fund_name, alerts, out = _run_pipeline(path, NAMING_71, ELEMENT_71)
    assert fund_name == "进取一号私募证券投资基金"
    assert alerts == []
    assert out["fund_code"] == "018456"
    assert out["unmatched"] == []
    assert out["data"] == {
        "审计报告_7.1 资产负债表_基金主代码_本年度": "018456",
        "审计报告_7.1 资产负债表_基金主代码_上年度": "018456",
        "审计报告_7.1 资产负债表_货币资金_本年度": 1000.5,
        "审计报告_7.1 资产负债表_货币资金_上年度": 900,
        "审计报告_7.1 资产负债表_结算备付金_本年度": 50,
        "审计报告_7.1 资产负债表_结算备付金_上年度": 40,
    }
```

其余 4 个 case 按场景表展开（期望值必须与 Task 2 各单测的语义断言一致，可直接复用 Task 2 的构造）。

- [ ] **Step 2: 运行测试**

Run: `cd backend && python -m pytest tests/test_audit_extraction_golden.py -v`
Expected: PASS（5 例）

- [ ] **Step 3: 全量回归**

Run: `cd backend && python -m pytest tests/ -x -q 2>&1 | tail -5`
对比基线（28 failed + 15 errors + test_channel_u_e2e 收集错误）：**不得新增失败**。

- [ ] **Step 4: 更新 P0 矩阵**

`docs/migration/P0_功能对齐矩阵.md` 的 G1 行改为（照抄 G2 行的 ✅ 格式）：

```markdown
| ~~G1~~ | ✅ 审计报告提取（`fund_extractor/audit/` + 上传路由 `/api/reports/{id}/audit-files` + 审计勾稽打通 scope=audit + 前端上传入口 + 字段/三阶段导出） | 大 | 已完成 2026-07-19：`backend/tests/test_audit_extraction_golden.py` 5 例 L3 黄金基准通过；`test_audit_service.py` / `test_audit_recon.py` / `test_audit_data_api.py` / `test_audit_export_api.py` 覆盖服务/勾稽/API/导出 |
```

- [ ] **Step 5: Commit**

```bash
cd /Users/amonmiao/Downloads/年报核对程序/数字员工
git add backend/tests/test_audit_extraction_golden.py docs/migration/P0_功能对齐矩阵.md
git commit -m "feat(audit): L3 黄金基准 + P0 矩阵标记 G1 完成"
```

---

## 依赖顺序与并行性

- Task 1 → Task 2 → Task 3（库层→服务层严格顺序）
- Task 3 的 `extract_and_persist` 调用 Task 4 的 `run_audit_reconciliation`：**Task 4 可与 Task 3 并行实现，但 Task 3 的测试需要 audit_recon.py 存在**；推荐顺序 1→2→4→3 或 3/4 同一提交窗口。
- Task 5 依赖 Task 3；Task 6 依赖 Task 5（同一文件追加）；Task 7 依赖 Task 5/6 的 HTTP 契约；Task 8 依赖 Task 1/2。
- 建议执行序：1 → 2 → 4 → 3 → 5 → 6 → 7 → 8。
