# 钩稽项 → 报告原文定位 设计

日期：2026-07-26
状态：已确认

## 背景与目标

审核工作台的"当期比对"与"跨期比对"标签页展示钩稽项（`UfaReconciliationResult`，含 `formula`、`leftValue`、`rightValue` 等聚合字段）。目前点击钩稽项无法定位到报告原文。本功能实现：点击钩稽项 → 解析公式左侧数据项 → 自动滚动并高亮原文中对应单元格；左侧含多个数据项时可循环切换。

## 现状

- 钩稽数据接口：`GET /reports/{reportId}/ufa-reconciliations?scope=current|cross`（`backend/app/routers/reconciliation.py`），前端类型 `UfaReconciliationResult`（`frontend/src/api/report.ts:663-680`）。
- 公式格式：等式 `expression = expression`，操作数为 UFA 四段式地址（表名_行名_列名_份额），支持 `+ - /`、`ROUND/SUM/MIN`、括号（解析逻辑在 `backend/src/fund_extractor/reconciliation/evaluator.py`）。
- 原文面板：`AuditWorkbenchView.vue` 中间区 `v-html` 渲染 `auditStore.contentHtml`，表格带 `data-node-id="table_N"`（`backend/app/services/docx_html_converter.py:218`，按文档顺序编号）。
- 已有定位机制：`frontend/src/views/audit-workbench/highlight.ts`，`HighlightPos { type, nodeId, ... }`，按 `data-node-id` 滚动高亮；`selectCrossResult` 含文本搜索兜底。
- 已落库字段：`UFAFieldValue`（`backend/app/models/models.py:596`）含 `ufa_key`、`source_table_index`、`source_row`、`source_col`，pipeline 运行时写入，历史数据无需重跑。

## 方案

### 1. 后端：API 输出左侧明细

每条 reconciliation 结果新增 `left_items` 字段：

```json
"left_items": [
  { "ufa_key": "...", "table_index": 12, "row": 3, "col": 2, "cell_text": "1,234.56" }
]
```

- 解析公式左侧 token（复用 `evaluator.py` 的表达式解析，仅取等号左侧的操作数 token）。
- 对每个 token 按 `run_id + ufa_key` 查询 `UFAFieldValue`（含容错/别名查找，与 store 查询语义保持一致）。
- 查不到的 token（聚合项、缺失字段）跳过，不报错。
- 仅输出 `left_items`，不改既有字段，保持向后兼容。
- 联调时验证 `source_table_index` 与 `data-node-id="table_N"` 编号一致（两者均按文档顺序数表）；若发现偏移，在 mapper 层统一校正。

### 2. 前端：定位与切换

- `report.ts`：`UfaReconciliationResult` 增加 `leftItems?: UfaReconciliationLeftItem[]`。
- `highlight.ts`：新增 `locateTableCell(container, tableIndex, row, col): Element | null`，定位 `[data-node-id="table_N"]` 内第 row 行第 col 列的 `<td>`，复用现有滚动与高亮样式。
- `AuditWorkbenchView.vue` 当期/跨期比对标签页：
  - 点击钩稽项 → 定位 `leftItems[0]`。
  - `leftItems.length > 1` 时，在钩稽项展开区显示切换条：`‹ 数据项 2/3 ›`，附当前项 ufa_key 简写与取值，循环切换。
- 兜底链：
  1. `table_index` + row/col 精确定位；
  2. 失败则按 `cell_text`/行名文本搜索（复用 `selectCrossResult` 的搜索定位）；
  3. 仍失败 toast 提示"未在原文中找到该数据项"。

### 3. 测试

- 后端：`backend/tests/test_ufa_reconciliations_api.py` 增加 `left_items` 断言（构造含 `UFAFieldValue` 的 fixture）。
- 前端：`frontend/src/views/audit-workbench/__tests__/ufaReconciliations.spec.ts` 覆盖：点击钩稽项触发定位、多数据项切换、兜底提示。

## 非目标

- 不定位公式右侧数据项。
- 不修改 extraction pipeline 与落库结构（仅读 `UFAFieldValue`）。
- 不做 bbox 级精确定位（以单元格为最小粒度）。
