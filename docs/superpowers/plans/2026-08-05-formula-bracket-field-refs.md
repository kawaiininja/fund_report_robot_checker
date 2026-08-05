# 公式 [字段] 方括号引用前后端对齐 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 后端公式解析器归一化 `[字段]` 方括号引用，使公式编辑器插入的 `[资产总计]` 在 validate / dry-run / batch-validate 中与裸字段名 `资产总计` 等价。

**Architecture:** 前端 `insertKey` 以 `[ufa_address]` 包裹字段引用（编辑器引用语法，字段取值展示依赖此格式），但后端 `FormulaParser` 的分词器把 `[`、`]` 当普通标识符字符，导致 `FieldRef.token` 带方括号、evaluator 按 `store.get_by_formula_token('[资产总计]')` 查找不到。修复点在 `FormulaParser._normalize` 增加一步方括号剥离（`re.sub(r"\[([^\[\]]+)\]", r"\1", ...)`），与前端正则提取语义完全一致；所有走 `parse()` 的消费方（在线校验、试算、批量校验、compat 门禁）一次到位，前端零改动。

**Tech Stack:** Python 3 / FastAPI / pytest（后端测试从 `backend/` 目录运行，`tests/conftest.py` 已注入 `src/` 到 `sys.path`）；前端 Vue 3 无改动。

## Global Constraints

- 已应用的 Alembic 迁移禁止修改（本计划不涉及迁移）。
- 既有勾稽公式语料（`docs/rule_engine/*.xlsx` 四个勾稽 sheet + DB 规则）不含方括号——剥离逻辑对既有公式必须是 no-op；`tests/test_formula_compat.py` 是回归门禁，必须全绿。
- 注意：`账务数据提取规则表.xlsx` 的正则列含方括号字符类（如 `组合[：:]\s*(\d{6})`），但那是提取规则正则、非勾稽公式，永远不经过 `FormulaParser`，不受本修复影响（语料扫描时已确认，勿误判为冲突）。
- UFA 地址文法（`app/services/ufa/address.py`）为 `[报告前缀:]<表名>[_份额]_<项目>_<期间>`，不含 `[`/`]`，剥离不会影响合法字段名。
- 全角方括号 `【】` 不在本次范围（前端只插入半角）。
- 未闭合/空方括号（`[abc`、`[]`）不剥离、保持字面量——与前端正则提取行为一致，最终表现为「字段不存在」，属可接受行为。
- 提交信息结尾带 `Co-Authored-By: Claude <noreply@anthropic.com>`。

---

### Task 1: 解析器方括号归一化

**Files:**
- Modify: `backend/src/fund_extractor/reconciliation/formula_parser.py`（`_normalize`，44-48 行区域）
- Test: `backend/tests/test_formula_parser_brackets.py`（新建）

**Interfaces:**
- Consumes: 既有 `FormulaParser.parse(formula: str) -> Equation`；`Equation.left/right`；`FieldRef.token: str`（`backend/src/fund_extractor/reconciliation/formula_ast.py`）。
- Produces: `FormulaParser.parse` 对 `[字段]` 输入产出 `FieldRef.token == '字段'`（不带方括号）。Task 2 的 API 测试依赖此行为。

- [ ] **Step 1: 写失败测试**

新建 `backend/tests/test_formula_parser_brackets.py`：

```python
"""公式编辑器 [字段] 方括号引用归一化测试。

前端公式编辑器以 [ufa_address] 包裹字段引用（insertKey），
解析器应将方括号剥离为裸字段名，使 validate / dry-run 与手写裸字段名等价。
未闭合或空方括号保持字面量（与前端正则提取行为一致）。
"""

import pytest

from fund_extractor.reconciliation.formula_ast import FieldRef
from fund_extractor.reconciliation.formula_parser import FormulaParser


@pytest.fixture
def parser():
    return FormulaParser()


class TestBracketFieldRefs:
    def test_single_bracketed_field_stripped(self, parser):
        eq = parser.parse("[资产总计] = 100")
        assert isinstance(eq.left, FieldRef)
        assert eq.left.token == "资产总计"

    def test_both_sides_and_arithmetic_stripped(self, parser):
        eq = parser.parse("[甲_公允价值(元)] = [乙_公允价值(元)] + [丙]")
        assert isinstance(eq.left, FieldRef)
        assert eq.left.token == "甲_公允价值(元)"
        assert isinstance(eq.right.left, FieldRef)
        assert eq.right.left.token == "乙_公允价值(元)"
        assert isinstance(eq.right.right, FieldRef)
        assert eq.right.right.token == "丙"

    def test_bracketed_field_with_quoted_hyphen_suffix(self, parser):
        eq = parser.parse("[账务_利润表_净利润] = [2.1 利润表_本期利润(净亏损以“-”号填列)]")
        assert isinstance(eq.right, FieldRef)
        assert eq.right.token == "2.1 利润表_本期利润(净亏损以“-”号填列)"

    def test_bare_formula_unchanged(self, parser):
        """回归：既有裸字段公式（无方括号）解析结果不变。"""
        eq = parser.parse("资产总计 = 负债合计 + 所有者权益")
        assert isinstance(eq.left, FieldRef)
        assert eq.left.token == "资产总计"
        assert eq.right.left.token == "负债合计"
        assert eq.right.right.token == "所有者权益"

    def test_brackets_inside_function_args_stripped(self, parser):
        """函数参数内的 [字段] 引用同样剥离（剥离先于函数归一化与等号切分）。"""
        eq = parser.parse("[合计] = SUM([甲], [乙]) + ROUND([丙], 2)")
        assert isinstance(eq.left, FieldRef)
        assert eq.left.token == "合计"
        assert eq.right.left.name == "SUM"
        assert eq.right.left.args[0].token == "甲"
        assert eq.right.left.args[1].token == "乙"
        assert eq.right.right.name == "ROUND"
        assert eq.right.right.args[0].token == "丙"

    def test_unclosed_bracket_kept_literal(self, parser):
        """未闭合方括号不剥离，token 保持字面量（后续表现为字段不存在）。"""
        eq = parser.parse("[资产总计 = 100")
        assert isinstance(eq.left, FieldRef)
        assert eq.left.token == "[资产总计"

    def test_empty_brackets_kept_literal(self, parser):
        eq = parser.parse("[] = 100")
        assert isinstance(eq.left, FieldRef)
        assert eq.left.token == "[]"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_formula_parser_brackets.py -v`
Expected: FAIL —— 前 4 个用例断言的 token 带方括号（如 `AssertionError: assert '[资产总计]' == '资产总计'`；裸公式/未闭合/空括号 3 个回归用例在修复前即通过）。

- [ ] **Step 3: 最小实现**

修改 `backend/src/fund_extractor/reconciliation/formula_parser.py` 的 `_normalize`：

```python
    _BRACKET_REF_RE = re.compile(r"\[([^\[\]]+)\]")

    def _normalize(self, formula: str) -> str:
        source = " ".join((formula or "").replace("\n", " ").split())
        # 公式编辑器以 [字段] 包裹字段引用：剥离方括号归一为裸字段名。
        # 与前端提取正则语义一致；未闭合/空方括号保持字面量。
        source = self._BRACKET_REF_RE.sub(r"\1", source)
        for i in ("一", "二", "三", "四", "五"):
            source = source.replace(f"(份额{i})", f"（份额{i}）")
        return self._normalize_fullwidth_functions(source)
```

注意：`_BRACKET_REF_RE` 定义为类属性（`FormulaParser` 类体内、`_normalize` 之前）；`re` 已在文件头部 import（第 13 行），无需新增 import。

- [ ] **Step 4: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_formula_parser_brackets.py -v`
Expected: PASS（7 个用例）。

- [ ] **Step 5: 回归既有解析测试与 compat 门禁**

Run: `cd backend && python -m pytest tests/test_formula_parser_field_parens.py tests/test_formula_semantics.py tests/test_formula_compat.py -v`
Expected: 全部 PASS（方括号剥离对既有语料为 no-op）。

- [ ] **Step 6: Commit**

```bash
git add backend/src/fund_extractor/reconciliation/formula_parser.py backend/tests/test_formula_parser_brackets.py
git commit -m "fix(formula): 解析器归一化 [字段] 方括号引用为裸字段名

Co-Authored-By: Claude <noreply@anthropic.com>"
```

---

### Task 2: API 层端到端回归（validate / dry-run / batch-validate 接受 [字段]）

**Files:**
- Modify: `backend/tests/test_formula_editor_api.py`（`TestBatchValidate` / `TestDryRun` 各加用例）
- Modify: `docs/superpowers/specs/2026-08-05-formula-editor-field-values-design.md`（「已知边界」节移除已修复项）

**Interfaces:**
- Consumes: Task 1 的 `FormulaParser.parse` 方括号归一化；既有 `_seed_report_with_fields(db)` helper（seed 字段 `资产总计_本期`/`负债合计_本期`/`所有者权益_本期`，值 100/40/60）；既有 `POST /api/recon-rules/validate`、`POST /api/formula-editor/dry-run`、`POST /api/formula-editor/batch-validate`。
- Produces: 无新接口——纯测试与文档任务。

- [ ] **Step 1: 写失败测试**

在 `backend/tests/test_formula_editor_api.py` 的 `TestDryRun` 类中追加：

```python
    def test_dry_run_bracketed_field_refs(self, client, db):
        """公式编辑器插入的 [字段] 引用应等价于裸字段名试算。"""
        report = _seed_report_with_fields(db)
        resp = client.post("/api/formula-editor/dry-run", json={
            "report_id": str(report.id),
            "formula": "[资产总计_本期] = [负债合计_本期] + [所有者权益_本期]",
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["status"] == "pass"
        assert float(body["left_value"]) == 100.0
        assert float(body["right_value"]) == 100.0
```

在 `TestBatchValidate` 类中追加：

```python
    def test_batch_validate_bracketed_field_refs(self, client):
        resp = client.post("/api/formula-editor/batch-validate", json={
            "items": [
                {"rule_no": "G-1", "sheet": "当期勾稽", "formula": "[资产总计_本期] = [负债合计_本期] + [所有者权益_本期]"},
            ]
        })
        assert resp.status_code == 200
        body = resp.json()
        assert body["invalid_count"] == 0
        assert body["results"][0]["valid"] is True
```

再在文件中追加单条在线校验的类（`POST /api/recon-rules/validate` 为前端实时校验入口）：

```python
class TestReconRulesValidateBracketed:
    def test_validate_bracketed_field_refs(self, client):
        resp = client.post("/api/recon-rules/validate", json={
            "formula": "[资产总计_本期] = [负债合计_本期] + [所有者权益_本期]",
        })
        assert resp.status_code == 200
        assert resp.json()["valid"] is True
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd backend && python -m pytest tests/test_formula_editor_api.py -v -k bracketed`
Expected: FAIL —— `test_dry_run_bracketed_field_refs` 的 `status` 为 `field_missing`（missing_fields 含 `'[资产总计_本期]'`），而非 `pass`。

注：若 Task 1 已先完成，此处直接 PASS 属正常（两任务可在同一工作流中序贯执行，RED 状态在 Task 1 之前捕获）；执行顺序要求本任务测试与 Task 1 实现同时存在于工作区。

- [ ] **Step 3: 运行测试确认通过**

Run: `cd backend && python -m pytest tests/test_formula_editor_api.py -v`
Expected: 全部 PASS（含既有用例）。

- [ ] **Step 4: 全量后端回归**

Run: `cd backend && python -m pytest -x -q`
Expected: 全部 PASS。重点关注 `test_formula_compat.py`（勾稽公式 compat 门禁）与 `test_rule_change*`（保存钩子的公式校验路径）。

- [ ] **Step 5: 同步设计文档「已知边界」节**

修改 `docs/superpowers/specs/2026-08-05-formula-editor-field-values-design.md`，将「已知边界（backlog）」节中第 2 条移除，替换为：

```markdown
- ~~前端 `[字段]` 引用格式与后端解析不一致~~（2026-08-05 已修复：`FormulaParser._normalize` 剥离方括号）
```

- [ ] **Step 6: Commit**

```bash
git add backend/tests/test_formula_editor_api.py docs/superpowers/specs/2026-08-05-formula-editor-field-values-design.md
git commit -m "test(formula): API 层 [字段] 引用回归用例 + 设计文档边界项闭环

Co-Authored-By: Claude <noreply@anthropic.com>"
```

---

## 明确不做（YAGNI）

- 前端不改动：`insertKey` 继续插入 `[字段]` 格式（字段取值展示功能依赖此引用语法）。
- 不处理全角 `【】`、嵌套方括号、`ufa_address` 本身含方括号（语料扫描已确认不存在，见 Global Constraints）。
- 不动 `app/services/ufa/table_index.py`（通道 U 审核路径，其公式来自 DB 既有规则、不含方括号，且不使用 `FormulaParser`）。
- 不动 `formula_semantics` 的关键词匹配逻辑（方括号剥离后文本与既有公式形态一致，warnings 行为不变）。
