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
- **loadRules 的 extraction 分支必须按 chip 分流**（外部评审确认）：删除 accountExtraction 分支后，extraction 分支改为 `if (isAcctSheetActive.value) { loadAcctExtRules() } else { loadExtractionRules() }`。否则「恢复到账务 chip 激活状态的页面加载」与「切出再切回 extraction tab（watch(activeTab) → loadRules）」两条路径下账务表格空白/陈旧（已核实 `loadAcctExtSheets` 只加载 sheet 列表、从不加载行数据）。
- 账务 sheet 列表加载失败的降级：`loadAcctExtSheets` 失败时 `acctExtSheets=[]` → 账务 chip 不渲染，ext 三个 chip 不受影响；加一条非阻塞 toast 提示「账务提取规则加载失败」。

### 3. 视图状态与注册表

- `rules_engine/accountExtraction` 注册行停用：加入 `backend/scripts/seed_page_modules.py` 的 `DEPRECATED_MODULES`，并从 `MODULES_DATA` 移除其条目（2026-08-03 刚补入，本次迁移使其生命周期终结）。
- acctExt 视图状态并入 `extraction` 模块 state，键名加前缀：`acctActiveSheet` / `acctPage` / `acctSearch` / `acctColumnVisibility`；`bindStateToConfig('accountExtraction', …)` 删除，改绑到 extraction 的 handler 中，**`acctActiveSheet` / `acctPage` 必须进入 immediateKeys**（沿用现有即时保存语义，chip/翻页切换立即落库，无需额外 flush）。`acctExtPageSize` 是常量 20（RulesView.vue:1172），不持久化、不在迁移清单内。两个 columnVisibility ref 各自独立绑定（`columnVisibility` / `acctColumnVisibility`），读取侧天然分流，无需额外 computed（二者当前本就无模板消费点，纯持久化状态）。seed 中 extraction 的 `config_schema` 同步补充这四个键（后端 `validate_state` 对未知键宽容，旧状态不丢）。
- 历史兼容（均须在 `await loadAcctExtSheets()` 完成之后执行，否则 `acctExtSheets[0]` 为 undefined）：
  - `?tab=accountExtraction` 深链 → 映射为 `extraction` 并选中账务 chip（`acctExtSheets[0]`）；
  - `_global.activeTab === 'accountExtraction'` 的历史视图状态 → 同样归一为 `extraction`（在 `_global` 的 state handler 中显式映射，优于依赖 tabMeta 守卫回退首个 tab）。
- 类型清理（可选）：`RuleTabKey` 中的 `'accountExtraction'` literal 删除（该类型带 `| string`，literal 纯装饰，`currentSubCategories()` / `loadRules` 的 ruleKind 查找不受影响）；`TabKey` 同步清理。
- 部署顺序：seed（停用 accountExtraction 注册行）必须先于或随前端发布执行——FALLBACK_TAB_META 删除条目后，若注册表旧行仍 active，tab 栏会出现无内容块的幽灵入口；不采用「保留 FALLBACK 条目作防御」（fallback 启用时该条目恰恰会渲染出空白 tab）。
- 回滚预案：本设计保留全部 acctExt ref/handler/模板块，回滚只需三处——seed 重新启用注册行、恢复顶层 v-if 模板块、恢复 FALLBACK/registry tab 入口。

### 4. 测试

- `RulesView.spec.ts` 更新：
  - mock 两个 sheets API（`listExtractionRuleSheets` + `listAccountRuleSheets`），fixture 至少各 1 个 sheet；
  - 顶层 tab 数 6 → 5（fallback 路径同步移除 accountExtraction）；
  - extraction tab chip 行包含账务 chip；
  - 选中账务 chip 渲染账务表格（标题/工具栏切换）；
  - 新增用例：`?tab=accountExtraction` 深链映射（含时序：sheets 加载完成后选中账务 chip）；`_global.activeTab='accountExtraction'` 归一为 extraction；账务 chip 下导出/新增调 account-extraction API 而非 extraction API；账务 sheets 加载失败时 ext 三 chip 仍可用且出现非阻塞提示。
- seed：手动执行验证 `accountExtraction` 置为 `is_active=false`，extraction config_schema 更新。

## 非目标

- 不合并后端两条管线（`/extraction-rules` 与 `/account-extraction-rules` 保持独立）。
- 不清理 DB 中 `rules_engine/accountExtraction` 的历史视图状态行（孤儿，无害）。
- 不改账务/数据提取任何增删改、导入导出逻辑。
