# 账务提取并入数据提取 tab — 设计文档

日期：2026-08-04
状态：已获用户批准（方案：前端合并）

## 背景

规则引擎页顶层现有「💰 账务提取」tab（注册表条目 `rules_engine/accountExtraction`，2026-08-03 补注册），其内容与「数据提取」tab 高度同构：均为「sheet chips + 搜索栏 + 规则表格 + 分页 + 增删改弹窗」，复用同一套 `sub-cat-chip` / `ext-table` 样式。两者后端为独立管线：

- 数据提取：`/api/extraction-rules`，数据源 `docs/rule_engine/表格提取规则表.xlsx`，sheets = `表格要素提取规则` | `表格命名规则（关键词）` | `3.1 主要会计数据和财务指标提取规则`
- 账务提取：`/api/account-extraction-rules`，数据源 `docs/rule_engine/账务数据提取规则表.xlsx`，sheets = `账务数据提取规则`

目标：移除顶层账务提取 tab，其 sheet chip（`账务数据提取规则 (N)`）追加到数据提取 tab 的 chip 行末尾（自然位于「3.1」之后），交互与样式与现有 chip 完全一致。

## 方案：前端合并（后端零改动）

### 1. UI 结构

- 删除：
  - 模板中 `v-if="activeTab === 'accountExtraction'"` 的顶层 card；
  - `FALLBACK_TAB_META` 中的 `accountExtraction` 条目；
  - `loadRules()` 中 accountExtraction 分支；
  - `TabKey` 注释/类型中的相关引用。
- 数据提取 tab 的 chip 行（`rules-toolbar-left`）渲染 `extSheets` + `acctExtSheets`，统一 `sub-cat-chip` 样式与 `name (rows)` 文案。
- 新增 computed `isAcctSheetActive`：当前 chip 是否属于账务 sheet（按名称是否出现在 `acctExtSheets` 判定，不做字符串硬编码比较）。选中账务 chip 且 `activeTab === 'extraction'` 时：
  - card 标题切换为「账务数据提取规则表 ({{ acctExtTotal }} 条)」；
  - 工具栏右侧按钮、搜索栏、表格、分页、增删改/导入导出弹窗整体复用现有 acctExt 模板块（渲染条件改为 `activeTab === 'extraction' && isAcctSheetActive`）；
  - 报告类型下拉保持仅对 `表格命名规则（关键词）` / `表格要素提取规则` 显示（现有条件天然满足，不受影响）。

### 2. 数据流

- `loadExtSheets` / `loadAcctExtSheets` 均在 onMounted 加载（保持现状，减少行为变化）。
- chip 点击入口统一为 `handleSheetChip(name)`：按名称归属（是否存在于 `acctExtSheets`）分流到现有 `handleExtSheetChip` / `handleAcctExtSheetChip` 的重置与加载逻辑，模板只绑定这一个入口。
- rows 管线（`loadExtractionRules` / `loadAcctExtRules`）与增删改/导入导出 API 调用不动。

### 3. 视图状态与注册表

- `rules_engine/accountExtraction` 注册行停用：加入 `backend/scripts/seed_page_modules.py` 的 `DEPRECATED_MODULES`，并从 `MODULES_DATA` 移除其条目（2026-08-03 刚补入，本次迁移使其生命周期终结）。
- acctExt 视图状态并入 `extraction` 模块 state，键名加前缀：`acctActiveSheet` / `acctPage` / `acctSearch` / `acctColumnVisibility`；`bindStateToConfig('accountExtraction', …)` 删除，改绑到 extraction 的 handler 中。seed 中 extraction 的 `config_schema` 同步补充这四个键（后端 `validate_state` 对未知键宽容，旧状态不丢）。
- 历史兼容：
  - `?tab=accountExtraction` 深链 → 映射为 `extraction` 并选中账务 chip（`acctExtSheets[0]`）；
  - `_global.activeTab === 'accountExtraction'` 的历史视图状态 → 同样归一为 `extraction`（在 `_global` 的 state handler 中显式映射，优于依赖 tabMeta 守卫回退首个 tab）。

### 4. 测试

- `RulesView.spec.ts` 更新：
  - 顶层 tab 数 6 → 5（fallback 路径同步移除 accountExtraction）；
  - extraction tab chip 行包含账务 chip；
  - 选中账务 chip 渲染账务表格（标题/工具栏切换）。
- seed：手动执行验证 `accountExtraction` 置为 `is_active=false`，extraction config_schema 更新。

## 非目标

- 不合并后端两条管线（`/extraction-rules` 与 `/account-extraction-rules` 保持独立）。
- 不清理 DB 中 `rules_engine/accountExtraction` 的历史视图状态行（孤儿，无害）。
- 不改账务/数据提取任何增删改、导入导出逻辑。
