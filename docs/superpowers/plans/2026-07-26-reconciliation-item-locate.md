# 钩稽项 → 报告原文定位 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 审核工作台"当期比对"/"跨期比对"标签页中，点击钩稽项解析公式左侧数据项并定位高亮报告原文对应单元格，多数据项可循环切换。

**Architecture:** 后端在 `GET /reports/{id}/ufa-reconciliations` 响应中为每条结果新增 `left_items`（解析公式左侧 FieldRef token → 查已落库 `UFAFieldValue` 的 `source_table_index/source_row/source_col`）；前端新增 `locateTableCell` 精确定位 + 文本兜底，钩稽项卡片增加点击定位与 `‹ 数据项 i/n ›` 切换条。

**Tech Stack:** FastAPI + SQLAlchemy + pydantic（后端），Vue 3 composition API + TS + vitest/jsdom（前端）。

**Spec:** `docs/superpowers/specs/2026-07-26-reconciliation-item-locate-design.md`

## Global Constraints

- 后端仅读 `UFAFieldValue`，不改 extraction pipeline 与落库结构，历史数据无需重跑。
- API 只新增 `left_items` 字段，不改既有字段，保持向后兼容。
- 查不到定位的 token（聚合项、缺失字段）跳过，不报错。
- 前端定位兜底链：table_index+row/col → cell_text 文本搜索 → toast「未在原文中找到该数据项」。
- 现有测试不得破坏：后端 `backend/tests/`，前端 `frontend/src/views/audit-workbench/__tests__/`。

## 关键背景（实现者需知）

- 公式解析器：`backend/src/fund_extractor/reconciliation/formula_parser.py` 的 `FormulaParser().parse(formula)` 返回 `Equation(left, right, source)`；AST 节点在 `formula_ast.py`：`FieldRef(token)` / `BinaryOp(op,left,right)` / `FunctionCall(name,args)` / `Number(value)`。
- UFA 地址规范化：`UFAStore._norm(key)` = `re.sub(r"\s+"," ",key).strip()`；别名：`UFAStore().formula_alias(token)`（空 store 实例即可用于前缀/PREFIX_MAP 别名）。
- `UFAFieldValue`（`backend/app/models/models.py:596`）：`run_id`（= extraction run id）、`ufa_address`、`raw_value`、`source_table_index/source_row/source_col`。
- `UFAReconciliationRun.extract_run_id` 关联 extraction run（models.py:630）。
- 原文 HTML 表格带 `data-node-id="table_N"`（`backend/app/services/docx_html_converter.py:218`，0 起按文档顺序）；`source_table_index` 同为 0 起文档顺序（`extraction/field_extractor.py:186` 等），理论上对齐；Task 5 含验证步骤，文本兜底可覆盖个别偏移。
- 前端原文容器：`useAuditWorkbench.ts` 的 `contentRef`（`:53`），视图绑定在 `AuditWorkbenchView.vue:258` 的 `div.doc-viewport`。
- 现有定位工具：`frontend/src/views/audit-workbench/highlight.ts` 的 `scrollToHighlightTarget(container, target)`、`flashIssueTarget(el)`（可复用于 `<td>`）。
- 视图 toast：`AuditWorkbenchView.vue:23` `const toast: any = inject('toast')`，composable 函数以 `toastFn` 参数接收（参照 `handleDownload(toastFn)`，`:809`）。
- 跨期卡片现有点击：`selectCrossResult(row)`（`useAuditWorkbench.ts:625`，文本搜索定位）；当期卡片当前无点击行为。

---

### Task 1: 后端 left_items 解析 helper

**Files:**
- Create: `backend/app/services/recon_left_items.py`
- Test: `backend/tests/test_recon_left_items.py`

**Interfaces:**
- Produces:
  - `collect_left_tokens(formula: str) -> list[str]` — 公式等号左侧的 FieldRef token，按出现顺序去重；解析失败返回 `[]`。
  - `resolve_left_items(formula: str, fields: Iterable[UFAFieldValue]) -> list[dict]` — 每项 `{"ufa_key": str, "table_index": int|None, "row": int|None, "col": int|None, "cell_text": str}`；查不到的 token 跳过。
- Consumes: `FormulaParser`（fund_extractor.reconciliation.formula_parser）、`UFAStore.formula_alias`。

- [ ] **Step 1: 写失败测试**

`backend/tests/test_recon_left_items.py`：

```python
"""recon_left_items: 公式左侧数据项解析与定位解析。"""

from types import SimpleNamespace

from app.services.recon_left_items import collect_left_tokens, resolve_left_items


def _field(ufa_address, raw_value="1,234.56", table_index=3, row=2, col=1):
    return SimpleNamespace(
        ufa_address=ufa_address,
        raw_value=raw_value,
        source_table_index=table_index,
        source_row=row,
        source_col=col,
    )


class TestCollectLeftTokens:
    def test_simple_equation(self):
        assert collect_left_tokens("A_项目_期间 = B_项目_期间") == ["A_项目_期间"]

    def test_binary_and_function(self):
        tokens = collect_left_tokens("a_x_y + MIN(b_1, b_1, c_2) = d_3")
        assert tokens == ["a_x_y", "b_1", "c_2"]  # 去重、保序、不含右侧 token

    def test_real_world_min_formula(self):
        formula = (
            "3.1 主要会计数据和财务指标_期末可供分配利润_上年度（份额一） = "
            "MIN(中报_6.4.7.8 未分配利润（份额一）_上年度末_已实现部分, "
            "中报_6.4.7.8 未分配利润（份额一）_上年度末_未分配利润合计)"
        )
        tokens = collect_left_tokens(formula)
        assert tokens == ["3.1 主要会计数据和财务指标_期末可供分配利润_上年度（份额一）"]

    def test_parse_failure_returns_empty(self):
        assert collect_left_tokens("not a formula") == []
        assert collect_left_tokens("") == []


class TestResolveLeftItems:
    def test_exact_match(self):
        fields = [_field("A_项目_期间")]
        items = resolve_left_items("A_项目_期间 = B_项目_期间", fields)
        assert items == [{
            "ufa_key": "A_项目_期间",
            "table_index": 3,
            "row": 2,
            "col": 1,
            "cell_text": "1,234.56",
        }]

    def test_whitespace_normalized_match(self):
        fields = [_field("A_项目 _期间")]
        items = resolve_left_items("A_项目  _期间 = B", fields)
        assert len(items) == 1

    def test_missing_token_skipped(self):
        fields = [_field("A_项目_期间")]
        items = resolve_left_items("A_项目_期间 + ZZZ_无此字段 = B", fields)
        assert [i["ufa_key"] for i in items] == ["A_项目_期间"]

    def test_no_fields_returns_empty(self):
        assert resolve_left_items("A = B", []) == []
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && python -m pytest tests/test_recon_left_items.py -v`
Expected: FAIL（`ModuleNotFoundError: app.services.recon_left_items`）

- [ ] **Step 3: 实现 helper**

`backend/app/services/recon_left_items.py`：

```python
"""钩稽公式左侧数据项解析：公式 → FieldRef token → UFAFieldValue 定位信息。"""

from __future__ import annotations

import re
from typing import Iterable

from fund_extractor.reconciliation.formula_ast import (
    BinaryOp,
    Expression,
    FieldRef,
    FormulaParseError,
    FunctionCall,
)
from fund_extractor.reconciliation.formula_parser import FormulaParser


def _norm(key: str) -> str:
    """与 UFAStore._norm 一致：压缩连续空白。"""
    return re.sub(r"\s+", " ", key or "").strip()


def collect_left_tokens(formula: str) -> list[str]:
    """收集公式等号左侧的 FieldRef token（按出现顺序去重）。解析失败返回 []。"""
    try:
        equation = FormulaParser().parse(formula or "")
    except (FormulaParseError, ValueError):
        return []

    tokens: list[str] = []

    def walk(expr: Expression) -> None:
        if isinstance(expr, FieldRef):
            if expr.token not in tokens:
                tokens.append(expr.token)
        elif isinstance(expr, BinaryOp):
            walk(expr.left)
            walk(expr.right)
        elif isinstance(expr, FunctionCall):
            for arg in expr.args:
                walk(arg)

    walk(equation.left)
    return tokens


def resolve_left_items(formula: str, fields: Iterable) -> list[dict]:
    """把公式左侧 token 解析为原文定位明细。

    fields: UFAFieldValue 行（需有 ufa_address/raw_value/source_table_index/
    source_row/source_col 属性）。查不到的 token（聚合项、缺失字段）跳过。
    """
    tokens = collect_left_tokens(formula)
    if not tokens:
        return []

    from fund_extractor.ufa.store import UFAStore  # 延迟导入，避免无依赖场景代价

    alias_store = UFAStore()  # 仅用于 formula_alias（前缀/PREFIX_MAP 别名）
    by_key: dict[str, object] = {}
    for f in fields:
        key = _norm(f.ufa_address)
        if key not in by_key:
            by_key[key] = f

    items: list[dict] = []
    for token in tokens:
        field = by_key.get(_norm(token))
        if field is None:
            field = by_key.get(_norm(alias_store.formula_alias(token)))
        if field is None:
            continue
        items.append({
            "ufa_key": field.ufa_address,
            "table_index": field.source_table_index,
            "row": field.source_row,
            "col": field.source_col,
            "cell_text": field.raw_value or "",
        })
    return items
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend && python -m pytest tests/test_recon_left_items.py -v`
Expected: PASS（8 个用例）

- [ ] **Step 5: Commit**

```bash
git add backend/app/services/recon_left_items.py backend/tests/test_recon_left_items.py
git commit -m "feat(recon): 公式左侧数据项解析 helper（token 收集 + UFAFieldValue 定位解析）"
```

---

### Task 2: 后端 API 输出 left_items

**Files:**
- Modify: `backend/app/routers/reconciliation.py`（schema `:81-94`，endpoint `get_ufa_reconciliations` `:375-428`）
- Test: `backend/tests/test_ufa_reconciliations_api.py`

**Interfaces:**
- Consumes: Task 1 的 `resolve_left_items`。
- Produces: `UFAReconciliationResultOut.left_items: list[UFALeftItemOut]`，序列化字段 `{ufa_key, table_index, row, col, cell_text}`；前端 Task 3 依赖此结构。

- [ ] **Step 1: 写失败测试**

在 `backend/tests/test_ufa_reconciliations_api.py` 的 `TestUfaReconciliationsApi` 内追加：

```python
    def test_left_items_resolved_from_field_values(self, client, db):
        """公式左侧数据项应从 UFAFieldValue 解析出原文定位明细。"""
        from app.models.models import UFAExtractionRun, UFAFieldValue

        fund = seed_fund(db, code="888020", name="定位明细基金")
        report = seed_report(db, fund=fund, report_type="年报")
        db.commit()

        extract_run = UFAExtractionRun(
            id=uuid.uuid4(), report_id=report.id, fund_code=fund.code,
            report_type=report.report_type, period="2025", status="success",
        )
        db.add(extract_run)
        db.flush()

        db.add(UFAFieldValue(
            id=uuid.uuid4(), run_id=extract_run.id, report_id=report.id,
            category="bs", ufa_address="4.1 资产负债表_货币资金_期末",
            label="货币资金", raw_value="1,234.56", numeric_value=1234.56,
            source_table_index=5, source_row=2, source_col=1,
        ))

        recon_run = UFAReconciliationRun(
            id=uuid.uuid4(), extract_run_id=extract_run.id,
            report_id=report.id, scope="current", status="success",
        )
        db.add(recon_run)
        db.flush()

        db.add(UFAReconciliationResult(
            id=uuid.uuid4(), run_id=recon_run.id,
            rule_code="LOC-001", rule_name="定位规则",
            formula="4.1 资产负债表_货币资金_期末 + ZZZ_缺字段 = 4.1 资产负债表_资产合计_期末",
            status="failed", severity="warning",
            left_value="1234.56", right_value="0",
        ))
        db.commit()

        res = client.get(f"/api/reports/{report.id}/ufa-reconciliations?scope=current")
        assert res.status_code == 200
        items = res.json()["results"][0]["left_items"]
        # ZZZ_缺字段 查不到 → 跳过；右侧 token 不出现
        assert items == [{
            "ufa_key": "4.1 资产负债表_货币资金_期末",
            "table_index": 5,
            "row": 2,
            "col": 1,
            "cell_text": "1,234.56",
        }]

    def test_left_items_empty_when_no_fields(self, client, db):
        """无提取字段时 left_items 为空数组而非报错。"""
        report, current_run, _, _, _ = self._create_runs_pair(db)

        res = client.get(f"/api/reports/{report.id}/ufa-reconciliations?scope=current")
        assert res.status_code == 200
        assert res.json()["results"][0]["left_items"] == []
```

- [ ] **Step 2: 跑测试确认失败**

Run: `cd backend && python -m pytest tests/test_ufa_reconciliations_api.py -v -k left_items`
Expected: FAIL（`KeyError: 'left_items'` 或断言失败）

- [ ] **Step 3: 实现 API 输出**

`backend/app/routers/reconciliation.py`：

a) 导入（文件顶部 import 区）：

```python
from ..services.recon_left_items import resolve_left_items
```

b) `UFAReconciliationResultOut` 前新增 schema，并给 `UFAReconciliationResultOut` 加字段：

```python
class UFALeftItemOut(BaseModel):
    ufa_key: str
    table_index: int | None = None
    row: int | None = None
    col: int | None = None
    cell_text: str = ""
```

```python
    left_items: list[UFALeftItemOut] = []
```

c) `get_ufa_reconciliations` 中，在查询 `results` 之后、构造响应之前，加载提取字段一次：

```python
    field_rows = (
        db.query(UFAFieldValue)
        .filter(UFAFieldValue.run_id == recon_run.extract_run_id)
        .all()
    )
```

d) 列表推导中给每条结果加 `left_items=resolve_left_items(r.formula, field_rows),`。

- [ ] **Step 4: 跑测试确认通过**

Run: `cd backend && python -m pytest tests/test_ufa_reconciliations_api.py -v`
Expected: 全部 PASS（含既有用例）

- [ ] **Step 5: Commit**

```bash
git add backend/app/routers/reconciliation.py backend/tests/test_ufa_reconciliations_api.py
git commit -m "feat(recon-api): ufa-reconciliations 输出 left_items 原文定位明细"
```

---

### Task 3: 前端类型与 API 映射

**Files:**
- Modify: `frontend/src/api/report.ts`（`:667-717`）
- Modify: `frontend/src/views/audit-workbench/auditPanelClassification.ts`（`CrossPanelRow` `:54-66`，`mapUfaCrossResultToCrossPanelRow` `:727-749`）
- Test: `frontend/src/views/audit-workbench/__tests__/ufaReconciliations.spec.ts`

**Interfaces:**
- Produces:
  - `UfaReconciliationLeftItem = { ufaKey: string; tableIndex: number | null; row: number | null; col: number | null; cellText: string }`（report.ts 导出）
  - `UfaReconciliationResult.leftItems: UfaReconciliationLeftItem[]`
  - `CrossPanelRow.leftItems?: UfaReconciliationLeftItem[]`（仅 `source === 'ufa-cross'` 时有值）
- Consumes: Task 2 的 API 响应 `left_items`。

- [ ] **Step 1: 写失败测试**

在 `ufaReconciliations.spec.ts` 追加：

```typescript
import { mapUfaCrossResultToCrossPanelRow } from '../auditPanelClassification'

describe('UFA leftItems mapping', () => {
  it('passes leftItems through to CrossPanelRow for cross rows', () => {
    const row: UfaReconciliationResult = {
      id: 'r1', ruleCode: 'CY-001', ruleName: '跨期规则',
      formula: 'A = B', status: 'failed', severity: 'warning',
      leftValue: '1', rightValue: '2', diffValue: '1', message: null,
      missingFields: [], placeholderFields: [], valueOrigin: 'real',
      leftItems: [
        { ufaKey: 'A_项目_期间', tableIndex: 5, row: 2, col: 1, cellText: '1,234.56' },
      ],
    }
    const panelRow = mapUfaCrossResultToCrossPanelRow(row)
    expect(panelRow.leftItems).toHaveLength(1)
    expect(panelRow.leftItems?.[0].tableIndex).toBe(5)
    expect(panelRow.leftItems?.[0].cellText).toBe('1,234.56')
  })
})
```

并给文件顶部 `mockResults` 的 5 个对象各加 `leftItems: [],`（类型改为必填后编译需要）。

- [ ] **Step 2: 跑测试确认失败**

Run: `cd frontend && npx vitest run src/views/audit-workbench/__tests__/ufaReconciliations.spec.ts`
Expected: FAIL（类型/断言错误：`leftItems` 不存在）

- [ ] **Step 3: 实现类型与映射**

`frontend/src/api/report.ts`，在 `UfaReconciliationResult` 之前新增：

```typescript
export interface UfaReconciliationLeftItem {
  ufaKey: string
  tableIndex: number | null
  row: number | null
  col: number | null
  cellText: string
}
```

`UfaReconciliationResult` 增加：

```typescript
  leftItems: UfaReconciliationLeftItem[]
```

`getUfaReconciliations` 的 map 内增加：

```typescript
      leftItems: Array.isArray(r.left_items)
        ? r.left_items.map((it: any) => ({
            ufaKey: String(it.ufa_key ?? ''),
            tableIndex: it.table_index == null ? null : Number(it.table_index),
            row: it.row == null ? null : Number(it.row),
            col: it.col == null ? null : Number(it.col),
            cellText: String(it.cell_text ?? ''),
          }))
        : [],
```

`auditPanelClassification.ts`：

```typescript
// CrossPanelRow 增加
  leftItems?: UfaReconciliationLeftItem[]

// mapUfaCrossResultToCrossPanelRow 返回对象中增加
    leftItems: row.leftItems,
```

（`UfaReconciliationResult` 已在此文件 import；追加 import 类型 `UfaReconciliationLeftItem`。）

- [ ] **Step 4: 跑测试确认通过**

Run: `cd frontend && npx vitest run src/views/audit-workbench/__tests__/`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/api/report.ts frontend/src/views/audit-workbench/auditPanelClassification.ts frontend/src/views/audit-workbench/__tests__/ufaReconciliations.spec.ts
git commit -m "feat(audit-frontend): leftItems 类型与跨期面板行透传"
```

---

### Task 4: 前端定位函数（单元格定位 + 文本兜底 + 切换辅助）

**Files:**
- Modify: `frontend/src/views/audit-workbench/highlight.ts`
- Create: `frontend/src/views/audit-workbench/reconLocate.ts`
- Test: `frontend/src/views/audit-workbench/__tests__/reconLocate.spec.ts`

**Interfaces:**
- Produces:
  - `findTableCell(container: ParentNode | null | undefined, tableIndex: number | null, row: number | null, col: number | null): Element | null`（highlight.ts）
  - `focusReconLeftItem(container: HTMLElement | null | undefined, item: UfaReconciliationLeftItem): boolean`（highlight.ts；先单元格定位，失败按 cellText 在 td/th 中搜索；命中则滚动+闪烁）
  - `nextLeftItemIndex(current: number, length: number, dir: 1 | -1): number`（reconLocate.ts，循环）
  - `shortUfaKey(ufaKey: string, maxLen?: number): string`（reconLocate.ts，展示用：取 `_` 分隔的倒数第 2 段（项目名），超长截断）
- Consumes: Task 3 的 `UfaReconciliationLeftItem`；highlight.ts 既有 `scrollToHighlightTarget`、`flashIssueTarget`。

- [ ] **Step 1: 写失败测试**

`frontend/src/views/audit-workbench/__tests__/reconLocate.spec.ts`：

```typescript
import { describe, it, expect, beforeEach } from 'vitest'
import { findTableCell, focusReconLeftItem } from '../highlight'
import { nextLeftItemIndex, shortUfaKey } from '../reconLocate'
import type { UfaReconciliationLeftItem } from '@/api/report'

function buildDoc(): HTMLElement {
  const el = document.createElement('div')
  el.innerHTML = `
    <table data-node-id="table_5">
      <tr><th>项目</th><th>期末</th></tr>
      <tr><td>货币资金</td><td>9,999.00</td></tr>
      <tr><td>应收账款</td><td>1,234.56</td></tr>
    </table>
    <table data-node-id="table_6">
      <tr><td>其他</td><td>1,234.56</td></tr>
    </table>`
  return el
}

describe('findTableCell', () => {
  let doc: HTMLElement
  beforeEach(() => { doc = buildDoc() })

  it('locates the exact cell by table index + row + col', () => {
    const cell = findTableCell(doc, 5, 2, 1)
    expect(cell?.textContent).toBe('1,234.56')
  })

  it('returns null for out-of-range row/col or missing table', () => {
    expect(findTableCell(doc, 5, 9, 1)).toBeNull()
    expect(findTableCell(doc, 5, 1, 9)).toBeNull()
    expect(findTableCell(doc, 99, 0, 0)).toBeNull()
    expect(findTableCell(doc, null, 0, 0)).toBeNull()
    expect(findTableCell(null, 5, 0, 0)).toBeNull()
  })
})

describe('focusReconLeftItem', () => {
  let doc: HTMLElement
  beforeEach(() => {
    doc = buildDoc()
    document.body.innerHTML = ''
    document.body.appendChild(doc)
  })

  const item = (over: Partial<UfaReconciliationLeftItem> = {}): UfaReconciliationLeftItem => ({
    ufaKey: '4.1_应收账款_期末', tableIndex: 5, row: 2, col: 1, cellText: '1,234.56', ...over,
  })

  it('highlights the exact cell and returns true', () => {
    const ok = focusReconLeftItem(doc, item())
    expect(ok).toBe(true)
    const cell = findTableCell(doc, 5, 2, 1)!
    expect(cell.classList.contains('highlight-flash')).toBe(true)
  })

  it('falls back to cellText search when table_index missing', () => {
    const ok = focusReconLeftItem(doc, item({ tableIndex: null }))
    expect(ok).toBe(true)
  })

  it('returns false when nothing matches', () => {
    expect(focusReconLeftItem(doc, item({ tableIndex: 99, cellText: '不存在值' }))).toBe(false)
  })
})

describe('nextLeftItemIndex', () => {
  it('cycles forward and backward', () => {
    expect(nextLeftItemIndex(0, 3, 1)).toBe(1)
    expect(nextLeftItemIndex(2, 3, 1)).toBe(0)
    expect(nextLeftItemIndex(0, 3, -1)).toBe(2)
  })
  it('stays at 0 for single item', () => {
    expect(nextLeftItemIndex(0, 1, 1)).toBe(0)
  })
})

describe('shortUfaKey', () => {
  it('shows the item segment of the UFA address', () => {
    expect(shortUfaKey('4.1 资产负债表_应收账款_期末')).toBe('应收账款')
  })
  it('truncates long text', () => {
    expect(shortUfaKey('一个很长很长的项目名超过了限制', 6)).toBe('一个很长很…')
  })
})
```

（注：`flashIssueTarget` 对非表格元素直接加 `highlight-flash` class；jsdom 下 `void el.offsetWidth` 与 `scrollTo` 可用——jsdom 的 `scrollTo` 存在于 Element 原型，如报 not-implemented 可在测试文件顶部 stub：`Element.prototype.scrollTo = () => {}`。）

- [ ] **Step 2: 跑测试确认失败**

Run: `cd frontend && npx vitest run src/views/audit-workbench/__tests__/reconLocate.spec.ts`
Expected: FAIL（`findTableCell`/`nextLeftItemIndex` 未导出）

- [ ] **Step 3: 实现**

`highlight.ts` 追加：

```typescript
export function findTableCell(
  container: ParentNode | null | undefined,
  tableIndex: number | null,
  row: number | null,
  col: number | null,
): Element | null {
  if (!container || tableIndex == null || row == null || col == null) return null
  const table = container.querySelector(`[data-node-id="table_${tableIndex}"]`)
  if (!table) return null
  const tr = table.querySelectorAll('tr')[row]
  if (!tr) return null
  return tr.querySelectorAll('td, th')[col] ?? null
}

function findCellByText(container: ParentNode, cellText: string): Element | null {
  const needle = cellText.trim()
  if (!needle) return null
  const cells = container.querySelectorAll('td, th')
  for (const cell of cells) {
    if ((cell.textContent || '').trim() === needle) return cell
  }
  for (const cell of cells) {
    if ((cell.textContent || '').includes(needle)) return cell
  }
  return null
}

export function focusReconLeftItem(
  container: HTMLElement | null | undefined,
  item: { tableIndex: number | null; row: number | null; col: number | null; cellText: string },
): boolean {
  if (!container) return false
  let target = findTableCell(container, item.tableIndex, item.row, item.col)
  if (!target && item.cellText) {
    target = findCellByText(container, item.cellText)
  }
  if (!target) return false
  scrollToHighlightTarget(container, target)
  flashIssueTarget(target)
  return true
}
```

新建 `frontend/src/views/audit-workbench/reconLocate.ts`：

```typescript
/** 钩稽项左侧数据项定位的纯辅助函数。 */

export function nextLeftItemIndex(current: number, length: number, dir: 1 | -1): number {
  if (length <= 1) return 0
  return (current + dir + length) % length
}

export function shortUfaKey(ufaKey: string, maxLen = 16): string {
  const parts = (ufaKey || '').split('_').filter(Boolean)
  // UFA 四段式：表名_项目_期间[_份额]，取项目段（倒数第 2 段）
  const text = parts.length >= 2 ? parts[parts.length - 2] : (parts[0] || ufaKey || '')
  return text.length > maxLen ? `${text.slice(0, maxLen - 1)}…` : text
}
```

- [ ] **Step 4: 跑测试确认通过**

Run: `cd frontend && npx vitest run src/views/audit-workbench/__tests__/reconLocate.spec.ts`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/views/audit-workbench/highlight.ts frontend/src/views/audit-workbench/reconLocate.ts frontend/src/views/audit-workbench/__tests__/reconLocate.spec.ts
git commit -m "feat(audit-frontend): 钩稽数据项原文单元格定位与切换辅助函数"
```

---

### Task 5: 交互接线（composable + 视图 + 切换条）

**Files:**
- Modify: `frontend/src/views/audit-workbench/useAuditWorkbench.ts`（import 区、`selectCrossResult` `:625`、return 块 `:870-898` 附近）
- Modify: `frontend/src/views/AuditWorkbenchView.vue`（当期卡片 `:493-531`、跨期卡片 `:564-593`、样式区）

**Interfaces:**
- Consumes: Task 4 的 `focusReconLeftItem`、`nextLeftItemIndex`、`shortUfaKey`；Task 3 的 `leftItems`。
- Produces（composable 新导出，视图使用）：
  - `reconLocate: Ref<{ key: string; items: UfaReconciliationLeftItem[]; index: number } | null>`
  - `selectReconRow(key: string, items: UfaReconciliationLeftItem[] | undefined, toastFn?: any): Promise<void>`
  - `cycleReconLeftItem(dir: 1 | -1, toastFn?: any): void`
  - `selectCrossResult(row: any, toastFn?: any)` 签名扩展（ufa-cross 且有 leftItems 时走新定位，否则保留旧文本搜索行为）

- [ ] **Step 1: composable 实现**

`useAuditWorkbench.ts`：

a) import 区追加：

```typescript
import { focusReconLeftItem, scrollToHighlightTarget, flashIssueTarget } from './highlight'
import { nextLeftItemIndex } from './reconLocate'
import type { UfaReconciliationLeftItem } from '@/api/report'
```

（`scrollToHighlightTarget`/`flashIssueTarget` 若已 import 则不重复。）

b) `selectCrossResult` 之前新增状态与函数：

```typescript
  // ---- 钩稽项 → 原文定位 ----
  const reconLocate = ref<{ key: string; items: UfaReconciliationLeftItem[]; index: number } | null>(null)

  async function locateLeftItem(item: UfaReconciliationLeftItem, toastFn?: any) {
    if (viewMode.value !== 'original') {
      viewMode.value = 'original'
    }
    if (!auditStore.contentHtml && reportId.value) {
      await auditStore.loadContent(reportId.value)
    }
    await nextTick()
    let ok = focusReconLeftItem(contentRef.value, item)
    if (!ok) {
      // 内容 DOM 可能尚未渲染完成，再试一次（对齐 selectIssue 的重试模式）
      await new Promise((resolve) => window.setTimeout(resolve, 120))
      ok = focusReconLeftItem(contentRef.value, item)
    }
    if (!ok) {
      toastFn?.warning?.('未在原文中找到该数据项')
    }
  }

  async function selectReconRow(key: string, items: UfaReconciliationLeftItem[] | undefined, toastFn?: any) {
    if (!items?.length) {
      toastFn?.info?.('该钩稽项无可定位的数据项')
      return
    }
    reconLocate.value = { key, items, index: 0 }
    await locateLeftItem(items[0], toastFn)
  }

  function cycleReconLeftItem(dir: 1 | -1, toastFn?: any) {
    const loc = reconLocate.value
    if (!loc) return
    const index = nextLeftItemIndex(loc.index, loc.items.length, dir)
    reconLocate.value = { ...loc, index }
    void locateLeftItem(loc.items[index], toastFn)
  }
```

c) `selectCrossResult` 改签名并在函数开头分流：

```typescript
  function selectCrossResult(row: any, toastFn?: any) {
    if (row?.source === 'ufa-cross' && Array.isArray(row?.leftItems) && row.leftItems.length > 0) {
      void selectReconRow(row.stableKey || row.ruleCode, row.leftItems, toastFn)
      return
    }
    // ……原有函数体保持不变……
  }
```

d) return 块导出追加：`reconLocate, selectReconRow, cycleReconLeftItem,`。

- [ ] **Step 2: 视图接线**

`AuditWorkbenchView.vue`：

a) script setup 的解构（`:29` 附近）追加 `reconLocate, selectReconRow, cycleReconLeftItem,`；并从 reconLocate 模块导入展示辅助：

```typescript
import { shortUfaKey } from './audit-workbench/reconLocate'
```

b) 当期比对卡片（`:493` 的 `div.current-recon-card`）加点击与切换条：

```html
              <div
                v-for="row in filteredUfaReconciliations"
                :key="row.id || row.ruleCode"
                class="current-recon-card"
                :class="['status-' + row.status, { 'status-invalid': isUnknownReconStatus(row.status) }]"
                @click="selectReconRow(row.id || row.ruleCode, row.leftItems, toast)"
                style="cursor: pointer;"
              >
```

在卡片内 `current-recon-message` div 之后（`</div>` 卡片结束前）插入：

```html
                <div
                  v-if="reconLocate && reconLocate.key === (row.id || row.ruleCode) && reconLocate.items.length > 1"
                  class="recon-locate-bar"
                  @click.stop
                >
                  <button class="recon-locate-btn" @click="cycleReconLeftItem(-1, toast)">‹</button>
                  <span class="recon-locate-count">数据项 {{ reconLocate.index + 1 }}/{{ reconLocate.items.length }}</span>
                  <button class="recon-locate-btn" @click="cycleReconLeftItem(1, toast)">›</button>
                  <span class="recon-locate-key" :title="reconLocate.items[reconLocate.index].ufaKey">
                    {{ shortUfaKey(reconLocate.items[reconLocate.index].ufaKey) }}
                  </span>
                  <span class="recon-locate-val">{{ reconLocate.items[reconLocate.index].cellText || '—' }}</span>
                </div>
```

c) 跨期卡片点击（`:573`）改为传 toast：

```html
              @click="selectCrossResult(row, toast)"
```

并在跨期卡片内 `value-origin-badge` div 之后插入同样的切换条（条件换成 `reconLocate.key === (row.stableKey || row.ruleCode)`）。

d) 样式区追加：

```css
.recon-locate-bar {
  display: flex;
  align-items: center;
  gap: 6px;
  margin-top: 6px;
  padding: 4px 8px;
  background: var(--color-bg-soft, #f6f8fa);
  border-radius: 6px;
  font-size: 12px;
}
.recon-locate-btn {
  border: 1px solid var(--color-border, #d0d7de);
  background: #fff;
  border-radius: 4px;
  width: 22px;
  height: 22px;
  cursor: pointer;
  line-height: 1;
}
.recon-locate-count { color: var(--color-text-secondary, #57606a); }
.recon-locate-key { font-weight: 500; }
.recon-locate-val { color: var(--color-text-secondary, #57606a); font-variant-numeric: tabular-nums; }
```

（CSS 变量名以视图现有样式为准，实现时对齐。）

- [ ] **Step 3: 验证 table_index ↔ table_N 对齐**

对一份有数据的报告跑通一次（或查既有诊断数据）：确认 `UFAFieldValue.source_table_index = N` 的字段确实落在原文 HTML `data-node-id="table_N"` 的表内。若发现系统性偏移（如差 1），在 `resolve_left_items` 出口统一校正并在代码注释说明；个别错位由 cellText 兜底覆盖。

- [ ] **Step 4: 全量回归**

Run: `cd backend && python -m pytest tests/ -x -q`
Run: `cd frontend && npx vitest run`
Expected: 全部 PASS（不许破坏既有用例）

- [ ] **Step 5: 浏览器手动验证**

启动前后端 dev server，打开审核工作台：
1. 当期比对点击一条钩稽项 → 原文滚动并高亮对应单元格；
2. 左侧含多数据项的钩稽项（如含 `MIN(a, b)`）→ 出现 `‹ 数据项 1/2 ›` 切换条，切换流畅；
3. 跨期比对 UFA 行点击 → 同上；legacy 行（无 leftItems）→ 保持旧文本搜索行为；
4. 无法定位的项 → toast 提示。

- [ ] **Step 6: Commit**

```bash
git add frontend/src/views/audit-workbench/useAuditWorkbench.ts frontend/src/views/AuditWorkbenchView.vue
git commit -m "feat(audit): 钩稽项点击定位报告原文，多数据项循环切换"
```

---

## Self-Review 记录

- Spec 覆盖：后端明细输出（Task 1-2）✓、前端定位+切换（Task 3-5）✓、兜底链（Task 4-5）✓、测试（每个 Task 内）✓。
- 非目标检查：未触碰右侧定位、pipeline、bbox ✓。
- 类型一致性：`left_items`/`leftItems`、`ufa_key`/`ufaKey`、`table_index`/`tableIndex` 映射在 Task 3 唯一定义，Task 4-5 复用 ✓。
