# 账务提取并入数据提取 tab 实施计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 移除规则引擎顶层「账务提取」tab，将其 sheet chip 与全部功能并入「数据提取」tab（chip 行末尾，3.1 之后），样式与交互保持一致。

**Architecture:** 前端合并，后端零接口改动。extraction tab 内并行加载两个 sheet 列表（ext + acctExt），chip 行拼接渲染；选中账务 chip 时复用现有 acctExt 数据管线/表格/弹窗。acctExt 视图状态以 `acct` 前缀并入 extraction 模块 state；`rules_engine/accountExtraction` 注册行经 seed 停用。

**Tech Stack:** Vue 3 `<script setup>` + Vitest + @vue/test-utils；FastAPI/SQLAlchemy（仅 seed 脚本）。

**Spec:** `docs/superpowers/specs/2026-08-04-account-extraction-into-extraction-tab-design.md`（本计划以其 fe3c7c9 版本为准）

## Global Constraints

- 后端 `/api/extraction-rules` 与 `/api/account-extraction-rules` 两条管线均不改动。
- `acctExtPageSize` 是常量 20（RulesView.vue:1172），不持久化、不进迁移清单。
- acctExt 全部 ref/handler/模板块保留（回滚预案依赖），仅改渲染条件与状态绑定。
- 部署顺序：seed 必须先于或随前端发布执行。
- 提交信息遵循仓库 conventional commits 中文风格（参照 `git log --oneline`）。

---

### Task 1: seed 脚本——停用 accountExtraction 注册行、extraction schema 补键

**Files:**
- Modify: `backend/scripts/seed_page_modules.py`（MODULES_DATA 中 accountExtraction 条目约在 106-126 行；extraction 条目在 70-87 行；DEPRECATED_MODULES 约 240 行）

**Interfaces:**
- Consumes: 现有 `DEPRECATED_MODULES` 机制（seed 时将列出模块置 `is_active=false`）。
- Produces: DB 中 `rules_engine/accountExtraction` → `is_active=false`；`rules_engine/extraction` 的 `config_schema` 含 `acctActiveSheet`/`acctPage`/`acctSearch`/`acctColumnVisibility` 四键。Task 2 的状态绑定依赖这些键名。

- [ ] **Step 1: 从 MODULES_DATA 删除 accountExtraction 条目，并加入 DEPRECATED_MODULES**

删除 2026-08-03 补入的整段（含其上方注释）：

```python
    # 账务提取：前端模块早已存在（FALLBACK_TAB_META 含该 tab），但注册表条目
    # 此前一直缺失，导致线上 tab 不渲染且视图状态保存 404。占用原 textAudit
    # 迁出后空出的 sort_order=50；公式编辑器由前端插在 reconciliation 之后。
    {
        "page_key": "rules_engine",
        "module_key": "accountExtraction",
        ...（整段删除）
    },
```

DEPRECATED_MODULES 改为：

```python
# 已迁移出原页面的历史模块（不在 MODULES_DATA 中）：seed 时将其置为停用，
# 防止注册表残留模块在前端 tab 栏形成无内容的幽灵入口。
# - rules_engine/textAudit：文字审核模块已迁入能力中心页（/capabilities）
# - rules_engine/accountExtraction：账务提取已并入数据提取 tab（前端合并，2026-08-04）
DEPRECATED_MODULES = [
    ("rules_engine", "textAudit"),
    ("rules_engine", "accountExtraction"),
]
```

- [ ] **Step 2: extraction 的 config_schema 补充四个 acct 键**

```python
    {
        "page_key": "rules_engine",
        "module_key": "extraction",
        "display_name": "数据提取",
        "icon": "📝",
        "rule_kind": "extraction",
        "sort_order": 30,
        "config_schema": {
            "type": "object",
            "properties": {
                "activeSheet": {"type": "string", "default": ""},
                "page": {"type": "integer", "default": 1},
                "pageSize": {"type": "integer", "default": 20},
                "search": {"type": "string", "default": ""},
                "reportType": {"type": "string", "default": ""},
                "columnVisibility": {"type": "object", "default": {}},
                "acctActiveSheet": {"type": "string", "default": ""},
                "acctPage": {"type": "integer", "default": 1},
                "acctSearch": {"type": "string", "default": ""},
                "acctColumnVisibility": {"type": "object", "default": {}}
            }
        }
    },
```

（以文件现状为准合并四个新键，其余键保持不变。）

- [ ] **Step 3: 语法检查并执行 seed**

```bash
cd backend
python3 -m py_compile scripts/seed_page_modules.py && python3 scripts/seed_page_modules.py 2>&1 | tail -1
```

Expected: `Seed complete: Inserted 0 modules, updated existing, deactivated 1 deprecated.`（deactivated 可能为 0——若运行中的 dev 后端已先行执行，则以下一步查库结果为准）

- [ ] **Step 4: 查库验证**

```bash
cd backend && python3 -c "
from app.core.database import SessionLocal
from app.models.models import PageModuleRegistry
db = SessionLocal()
r = db.query(PageModuleRegistry).filter_by(page_key='rules_engine', module_key='accountExtraction').first()
print('accountExtraction is_active =', r.is_active)
e = db.query(PageModuleRegistry).filter_by(page_key='rules_engine', module_key='extraction').first()
print('extraction schema keys =', sorted(e.config_schema['properties'].keys()))
db.close()
" 2>&1 | grep -v "sqlalchemy\|JWT\|FROM\|WHERE"
```

Expected: `accountExtraction is_active = False`；schema keys 含 `acctActiveSheet, acctColumnVisibility, acctPage, acctSearch`。

- [ ] **Step 5: Commit**

```bash
git add backend/scripts/seed_page_modules.py
git commit -m "chore(rules): 停用 rules_engine/accountExtraction 注册行，extraction schema 补 acct 键（账务提取并入数据提取）

Co-Authored-By: Claude <noreply@anthropic.com>"
```

---

### Task 2: RulesView script——状态绑定并入 extraction、_global 归一、深链映射、loadRules 分流

**Files:**
- Modify: `frontend/src/views/RulesView.vue`（状态绑定 1396-1420；onMounted 1421-1455；loadRules 388-396；loadAcctExtSheets 1177-1187）

**Interfaces:**
- Consumes: Task 1 的 schema 键名；`usePageConfig('rules_engine')` 的 `bindStateToConfig`（`frontend/src/composables/usePageConfig.ts:119`，签名为 `(moduleKey, stateRefs, {delay?, immediateKeys?})`，返回 handler `(data) => void`）。
- Produces（Task 3 模板依赖）:
  - `isAcctSheetActive: ComputedRef<boolean>` —— 当前激活 chip 是否为账务 sheet；
  - `handleSheetChip(name: string): void` —— chip 统一入口，按归属分流；
  - extraction 模块 state 键：`activeSheet/page/search/reportType/columnVisibility`（原样）+ `acctActiveSheet/acctPage/acctSearch/acctColumnVisibility`（新增）。

- [ ] **Step 1: 写失败测试——_global.activeTab='accountExtraction' 归一为 extraction**

在 `frontend/src/views/__tests__/RulesView.spec.ts` 的 `describe` 内追加（mock 结构沿用文件现有 beforeEach）：

```ts
  it('normalizes legacy _global.activeTab accountExtraction to extraction', async () => {
    ;(listStates as any).mockResolvedValue({
      states: [
        { moduleKey: '_global', version: 1, stateData: { activeTab: 'accountExtraction' } },
      ],
    })

    const wrapper = mount(RulesView, {
      global: { provide: { toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } } }
    })
    await new Promise(resolve => setTimeout(resolve, 150))

    const activeTabItem = wrapper.find('.tab-item.active')
    expect(activeTabItem.text()).toContain('Mock 数据提取')
  })
```

Run: `cd frontend && npx vitest run src/views/__tests__/RulesView.spec.ts -t "normalizes legacy"`
Expected: FAIL（当前 activeTab 无匹配 tab，无 `.tab-item.active` 元素或内容不符）

- [ ] **Step 2: 实现 _global 归一 handler**

`RulesView.vue` onMounted 中 `loadPageStates` 的 `'_global'` 项改为包装 handler（利用 saveGlobalState 返回的 handler 先映射再注入）：

```ts
  await loadPageStates({
    '_global': (data: Record<string, any>) => {
      // 历史兼容：账务提取已并入数据提取 tab，旧状态显式归一
      if (data.activeTab === 'accountExtraction') {
        data = { ...data, activeTab: 'extraction' }
      }
      saveGlobalState(data)
    },
    'classification': saveClassificationState,
    'fundInfo': saveFundInfoState,
    'extraction': saveExtractionState,
    'reconciliation': saveReconState
  })
```

注意：同时**删除** `'accountExtraction': saveAcctExtState` 这一项（见下一步整体替换）。

Run 同一测试。Expected: PASS。

- [ ] **Step 3: acctExt 状态并入 extraction 绑定**

替换 `saveExtractionState` / `saveAcctExtState`（1396-1420 行）为：

```ts
const saveExtractionState = bindStateToConfig('extraction', {
  activeSheet: extActiveSheet,
  page: extPage,
  search: extSearch,
  reportType: extReportType,
  columnVisibility: extColumnVisibility,
  // 账务提取 chip 的状态以 acct 前缀并入 extraction 模块（2026-08-04 合并）
  acctActiveSheet: acctExtActiveSheet,
  acctPage: acctExtPage,
  acctSearch: acctExtSearch,
  acctColumnVisibility: acctExtColumnVisibility
}, {
  immediateKeys: ['activeSheet', 'page', 'acctActiveSheet', 'acctPage']
})
```

`saveAcctExtState` 整个删除。注意绑定块在文件中的位置：`bindStateToConfig` 的调用顺序不影响功能（handler 由 loadPageStates 按 moduleKey 派发），保持原位即可。

- [ ] **Step 4: isAcctSheetActive + handleSheetChip**

在 `handleAcctExtSheetChip` 定义之后（约 1224 行后）新增：

```ts
// 当前激活 chip 是否属于账务 sheet（合并进数据提取 tab 后两套 chip 共一行）
const isAcctSheetActive = computed(() =>
  acctExtSheets.value.some(s => s.name === acctExtActiveSheet.value) && acctExtActiveSheet.value !== ''
)

// chip 统一入口：按名称归属分流到 ext / acctExt 管线
function handleSheetChip(name: string) {
  if (acctExtSheets.value.some(s => s.name === name)) {
    handleAcctExtSheetChip(name)
  } else {
    handleExtSheetChip(name)
  }
}
```

（`computed` 已在文件顶部 import。）

- [ ] **Step 5: loadRules 的 extraction 分支按 chip 分流**

```ts
  // 数据提取 tab 不走规则列表逻辑（改为展示表格提取规则表 Excel；
  // 账务 chip 激活时走账务管线，否则页面加载/切回 tab 时账务表格会空白）
  if (activeTab.value === 'extraction') {
    if (isAcctSheetActive.value) {
      loadAcctExtRules()
    } else {
      loadExtractionRules()
    }
    return
  }
```

并**删除**其后的 accountExtraction 分支：

```ts
  // 账务提取 tab 不走规则列表逻辑（改为展示账务数据提取规则表）
  if (activeTab.value === 'accountExtraction') {
    loadAcctExtRules()
    return
  }
```

- [ ] **Step 6: onMounted 时序——await loadAcctExtSheets 后再做深链映射**

onMounted 尾部当前为：

```ts
  await loadCategoryTree()
  loadRules()
  loadFundInfoSheets()
  loadExtSheets()
  loadReconSheets()
  loadAcctExtSheets()
})
```

调整为（queryTab 处理保持原位，仅扩展映射逻辑；sheets 加载提前 await）：

```ts
  // 账务 sheets 需先于深链映射/首次 loadRules 就绪，否则 acctExtSheets[0] 为 undefined
  await loadAcctExtSheets()

  // 支持通过 ?tab=xxx 定位子标签（如 /formula-editor 重定向而来）；
  // 历史深链 ?tab=accountExtraction 归一到数据提取 tab 并选中账务 chip
  const queryTab = route?.query?.tab
  if (queryTab === 'accountExtraction') {
    activeTab.value = 'extraction'
    if (acctExtSheets.value.length > 0 && !acctExtActiveSheet.value) {
      acctExtActiveSheet.value = acctExtSheets.value[0].name
    }
  } else if (typeof queryTab === 'string' && tabMeta.value[queryTab]) {
    activeTab.value = queryTab
  }

  await loadCategoryTree()
  loadRules()
  loadFundInfoSheets()
  loadExtSheets()
  loadReconSheets()
})
```

同时删除 onMounted 中部原有的 queryTab 处理段（`// 支持通过 ?tab=xxx 定位子标签…` 那段，约 1443-1447 行），避免重复。

注意顺序：loadRules 在 loadExtSheets 之前调用是当前现状（loadExtractionRules 内部会在 sheets 为空时自行 `await loadExtSheets()`，见 805-811 行），保持不变。

- [ ] **Step 7: loadAcctExtSheets 失败时非阻塞提示**

```ts
async function loadAcctExtSheets() {
  try {
    const data = await listAccountRuleSheets()
    acctExtSheets.value = data.sheets || []
    if (acctExtSheets.value.length > 0 && !acctExtActiveSheet.value) {
      acctExtActiveSheet.value = acctExtSheets.value[0].name
    }
  } catch (e) {
    console.warn('加载账务数据提取规则 sheet 列表失败', e)
    acctExtSheets.value = []
    // 非阻塞降级：仅账务 chip 缺席，数据提取其余 chip 不受影响
    toast?.warning?.('账务提取规则加载失败，数据提取其余功能不受影响')
  }
}
```

- [ ] **Step 8: 类型清理（可选但本计划执行）**

```ts
type TabKey = 'classification' | 'fundInfo' | 'extraction' | 'reconciliation' | string
type RuleTabKey = 'classification' | string
```

- [ ] **Step 9: 跑全部 RulesView 测试确认无回归**

Run: `cd frontend && npx vitest run src/views/__tests__/RulesView.spec.ts`
Expected: 5 个测试全 PASS（本任务未动模板，fallback 计数用例不受影响）

- [ ] **Step 10: Commit**

```bash
git add frontend/src/views/RulesView.vue frontend/src/views/__tests__/RulesView.spec.ts
git commit -m "feat(rules): 账务提取状态并入 extraction 模块，_global/深链归一，loadRules 按 chip 分流

Co-Authored-By: Claude <noreply@anthropic.com>"
```

---

### Task 3: RulesView 模板——chip 行合并、账务内容并入 extraction card、删除顶层 tab

**Files:**
- Modify: `frontend/src/views/RulesView.vue`（FALLBACK_TAB_META 47-54；extraction card 1787-1905；accountExtraction card 2107-2209）
- Test: `frontend/src/views/__tests__/RulesView.spec.ts`

**Interfaces:**
- Consumes: Task 2 的 `isAcctSheetActive`、`handleSheetChip`。
- Produces: 无新符号；模板渲染契约——extraction tab 内 `.sub-cat-chip` 含账务 chip；账务 chip 激活时 card 标题为「账务数据提取规则表」。

- [ ] **Step 1: 更新失败测试——fallback tab 数 6→5 + chip 行含账务 chip**

`RulesView.spec.ts` 中 `falls back to default tabs` 用例改断言：

```ts
    expect(tabItems.length).toBe(5) // classification, fundInfo, extraction, reconciliation, formulaEditor（textAudit 迁至能力中心，accountExtraction 并入数据提取）
```

新增 chip 合并用例（追加到 describe 内）：

```ts
  it('renders account-extraction chip inside extraction tab after 3.1 sheets', async () => {
    const { listExtractionRuleSheets } = await import('@/api/extractionRules')
    ;(listExtractionRuleSheets as any).mockResolvedValue({
      sheets: [
        { name: '表格要素提取规则', rows: 10 },
        { name: '表格命名规则（关键词）', rows: 8 },
        { name: '3.1 主要会计数据和财务指标提取规则', rows: 6 },
      ],
      filename: '表格提取规则表.xlsx'
    })
    const { listAccountRuleSheets } = await import('@/api/accountExtractionRules')
    ;(listAccountRuleSheets as any).mockResolvedValue({
      sheets: [{ name: '账务数据提取规则', rows: 12 }],
      filename: '账务数据提取规则表.xlsx'
    })
    ;(listStates as any).mockResolvedValue({
      states: [{ moduleKey: '_global', version: 1, stateData: { activeTab: 'extraction' } }],
    })

    const wrapper = mount(RulesView, {
      global: { provide: { toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } } }
    })
    await new Promise(resolve => setTimeout(resolve, 150))

    const chips = wrapper.findAll('.sub-cat-chip').map(c => c.text())
    expect(chips.some(t => t.includes('3.1 主要会计数据和财务指标提取规则'))).toBe(true)
    const acctIdx = chips.findIndex(t => t.includes('账务数据提取规则'))
    expect(acctIdx).toBeGreaterThan(-1)
    // 账务 chip 位于 3.1 之后（追加在 chip 行末尾）
    expect(acctIdx).toBe(chips.length - 1)
  })
```

并在文件顶部 mock 块补充（现有 mock 均无 accountExtractionRules）：

```ts
vi.mock('@/api/accountExtractionRules', () => ({
  listAccountRuleSheets: vi.fn().mockResolvedValue({ sheets: [], filename: '' }),
  listAccountRules: vi.fn().mockResolvedValue({ sheet: '', headers: [], items: [], total: 0 }),
  addAccountRuleRow: vi.fn(),
  updateAccountRuleRow: vi.fn(),
  deleteAccountRuleRow: vi.fn(),
  exportAccountRuleSheet: vi.fn(),
  importAccountRuleRows: vi.fn(),
}))
```

（导出名已核对 `frontend/src/api/accountExtractionRules.ts:22-72`，与上方一致。）

同时把 extractionRules 的 mock 修正为真实返回结构：

```ts
vi.mock('@/api/extractionRules', () => ({
  listExtractionRuleSheets: vi.fn().mockResolvedValue({ sheets: [], filename: '' }),
  listExtractionRules: vi.fn().mockResolvedValue({ sheet: '', headers: [], items: [], total: 0 }),
  addExtractionRuleRow: vi.fn(),
  updateExtractionRuleRow: vi.fn(),
  deleteExtractionRuleRow: vi.fn(),
  exportExtractionRuleSheet: vi.fn(),
  importExtractionRuleRows: vi.fn(),
}))
```

Run: `cd frontend && npx vitest run src/views/__tests__/RulesView.spec.ts`
Expected: 新用例 FAIL（账务 chip 未渲染），fallback 计数用例 FAIL（仍为 6）

- [ ] **Step 2: 删除 FALLBACK_TAB_META 的 accountExtraction 条目**

```ts
const FALLBACK_TAB_META: Record<string, { label: string; icon: string; ruleKind?: string }> = {
  classification: { label: '报告分类', icon: '🏷️', ruleKind: 'classification' },
  fundInfo: { label: '基金信息', icon: '📋' },
  extraction: { label: '数据提取', icon: '📝', ruleKind: 'extraction' },
  reconciliation: { label: '钩稽公式', icon: '🔗', ruleKind: 'reconciliation' },
  formulaEditor: { label: '公式编辑器', icon: '🧮' },
}
```

（以文件现状为准，仅删 `accountExtraction` 一行。）

- [ ] **Step 3: extraction card 的 chip 行与标题/工具栏条件化**

`rules-header` 区块（1789-1808 行）改为：

```html
      <div class="card-header rules-header">
        <span class="card-title">{{ isAcctSheetActive ? `账务数据提取规则表 (${acctExtTotal} 条)` : `表格提取规则表 (${extTotal} 条)` }}</span>
        <div class="rules-toolbar">
          <div class="rules-toolbar-left">
            <span
              v-for="s in extSheets"
              :key="s.name"
              class="sub-cat-chip"
              :class="{ active: !isAcctSheetActive && extActiveSheet === s.name }"
              @click="handleSheetChip(s.name)"
            >{{ s.name }} ({{ s.rows }})</span>
            <span
              v-for="s in acctExtSheets"
              :key="s.name"
              class="sub-cat-chip"
              :class="{ active: isAcctSheetActive && acctExtActiveSheet === s.name }"
              @click="handleSheetChip(s.name)"
            >{{ s.name }} ({{ s.rows }})</span>
          </div>
          <div class="rules-toolbar-right">
            <template v-if="!isAcctSheetActive">
              <button class="btn btn-sm" :disabled="extImporting" @click="handleExtImportClick">{{ extImporting ? '导入中...' : '📥 导入' }}</button>
              <input ref="extFileInput" type="file" accept=".xlsx,.xls" style="display: none;" @change="handleExtImport" />
              <button class="btn btn-sm" :disabled="extLoading" @click="handleExtExport">📤 导出</button>
              <button class="btn btn-sm btn-primary" @click="openExtAddModal">＋ 新增</button>
            </template>
            <template v-else>
              <button class="btn btn-sm" :disabled="acctExtImporting" @click="handleAcctExtImportClick">{{ acctExtImporting ? '导入中...' : '📥 导入' }}</button>
              <input ref="acctExtFileInput" type="file" accept=".xlsx,.xls" style="display: none;" @change="handleAcctExtImport" />
              <button class="btn btn-sm" :disabled="acctExtLoading" @click="handleAcctExtExport">📤 导出</button>
              <button class="btn btn-sm btn-primary" @click="openAcctExtAddModal">＋ 新增</button>
            </template>
          </div>
        </div>
      </div>
```

- [ ] **Step 4: filter-bar 与内容区条件化**

filter-bar（1811-1827 行）改为：

```html
      <!-- 搜索筛选栏 -->
      <div class="filter-bar">
        <template v-if="!isAcctSheetActive">
          <select
            v-if="extActiveSheet === '表格命名规则（关键词）' || extActiveSheet === '表格要素提取规则'"
            v-model="extReportType"
            class="form-select"
            style="width: auto; min-width: 120px;"
            @change="handleExtReportTypeChange"
          >
            <option value="">全部报告类型</option>
            <option value="年报">年报</option>
            <option value="中报">中报</option>
            <option value="季报">季报</option>
            <option value="审计报告">审计报告</option>
          </select>
          <input v-model="extSearch" type="text" placeholder="搜索表格名称或关键词..." @keydown.enter="handleExtSearch" />
          <button class="btn btn-sm" @click="handleExtSearch">🔍 搜索</button>
        </template>
        <template v-else>
          <input v-model="acctExtSearch" type="text" placeholder="搜索字段或科目..." @keydown.enter="handleAcctExtSearch" />
          <button class="btn btn-sm" @click="handleAcctExtSearch">🔍 搜索</button>
        </template>
      </div>
```

内容区（加载态/错误态/空态/表格/分页，1829-1904 行）：在现有 ext 各块外层包 `<template v-if="!isAcctSheetActive">…</template>`，再追加 `<template v-else>…</template>` 包裹从被删 accountExtraction card 平移过来的 acct 内容块（加载/错误/空态/表格/分页，原 2131-2208 行，v-else 链与分页的 v-if 条件原样保留，变量名不动）。表格块平移时保持 `ext-table-container`/`ext-table` 类名不变（风格一致）。

- [ ] **Step 5: 删除顶层 accountExtraction card**

删除 `<!-- 账务提取模块 … -->` 注释起的整个 `<div v-if="activeTab === 'accountExtraction'" class="card">…</div>`（2107-2209 行；其中弹窗部分 2211-2248 行的两个 modal **保留原位不动**——它们在 card 之外，属顶层弹窗）。card 内的工具栏/filter/状态/表格/分页已在 Step 3-4 平移，勿重复保留。

- [ ] **Step 6: 跑测试确认全绿**

Run: `cd frontend && npx vitest run src/views/__tests__/RulesView.spec.ts`
Expected: 全部 PASS（含 Task 2 新增归一用例与本任务两个更新/新增用例）

- [ ] **Step 7: Commit**

```bash
git add frontend/src/views/RulesView.vue frontend/src/views/__tests__/RulesView.spec.ts
git commit -m "feat(rules): 账务提取 chip 并入数据提取 tab，移除顶层 tab 与 fallback 条目

Co-Authored-By: Claude <noreply@anthropic.com>"
```

---

### Task 4: 补齐行为测试——深链映射、状态分流、加载失败降级

**Files:**
- Test: `frontend/src/views/__tests__/RulesView.spec.ts`

**Interfaces:**
- Consumes: Task 2/3 全部产出；`@/api/accountExtractionRules` 的 `exportAccountRuleSheet`、`addAccountRuleRow`。
- Produces: 无（纯测试任务）。

- [ ] **Step 1: 深链映射用例**

```ts
  it('maps legacy ?tab=accountExtraction deep link to extraction tab with acct chip selected', async () => {
    const { listAccountRuleSheets } = await import('@/api/accountExtractionRules')
    ;(listAccountRuleSheets as any).mockResolvedValue({
      sheets: [{ name: '账务数据提取规则', rows: 12 }],
      filename: '账务数据提取规则表.xlsx'
    })
    mockRoute.query = { tab: 'accountExtraction' }

    const wrapper = mount(RulesView, {
      global: { provide: { toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } } }
    })
    await new Promise(resolve => setTimeout(resolve, 150))

    expect(wrapper.find('.tab-item.active').text()).toContain('Mock 数据提取')
    const acctChip = wrapper.findAll('.sub-cat-chip').find(c => c.text().includes('账务数据提取规则'))
    expect(acctChip?.classes()).toContain('active')
  })
```

前置：spec 需 mock `vue-router` 的 `useRoute`（RulesView 顶层调用）。在 mock 区追加：

```ts
const mockRoute = { query: {} as Record<string, any> }
vi.mock('vue-router', () => ({
  useRoute: () => mockRoute,
}))
```

并在 `beforeEach` 中 `mockRoute.query = {}` 复位。

- [ ] **Step 2: 账务 chip 下导出走 account API 用例**

```ts
  it('calls account-extraction export API when acct chip is active', async () => {
    const acctApi = await import('@/api/accountExtractionRules')
    ;(acctApi.listAccountRuleSheets as any).mockResolvedValue({
      sheets: [{ name: '账务数据提取规则', rows: 12 }],
      filename: '账务数据提取规则表.xlsx'
    })
    ;(listStates as any).mockResolvedValue({
      states: [
        { moduleKey: '_global', version: 1, stateData: { activeTab: 'extraction' } },
        { moduleKey: 'extraction', version: 1, stateData: { acctActiveSheet: '账务数据提取规则' } },
      ],
    })

    const wrapper = mount(RulesView, {
      global: { provide: { toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } } }
    })
    await new Promise(resolve => setTimeout(resolve, 150))

    const exportBtn = wrapper.findAll('.btn').find(b => b.text().includes('导出'))
    await exportBtn!.trigger('click')
    expect(acctApi.exportAccountRuleSheet).toHaveBeenCalledWith('账务数据提取规则')
  })
```

- [ ] **Step 3: 账务 sheets 加载失败降级用例**

```ts
  it('keeps ext chips usable and warns non-blockingly when acct sheets fail to load', async () => {
    const { listExtractionRuleSheets } = await import('@/api/extractionRules')
    ;(listExtractionRuleSheets as any).mockResolvedValue({
      sheets: [{ name: '表格要素提取规则', rows: 10 }],
      filename: '表格提取规则表.xlsx'
    })
    const { listAccountRuleSheets } = await import('@/api/accountExtractionRules')
    ;(listAccountRuleSheets as any).mockRejectedValue(new Error('xlsx missing'))
    const toast = { success: vi.fn(), error: vi.fn(), warning: vi.fn() }
    ;(listStates as any).mockResolvedValue({
      states: [{ moduleKey: '_global', version: 1, stateData: { activeTab: 'extraction' } }],
    })

    const wrapper = mount(RulesView, { global: { provide: { toast } } })
    await new Promise(resolve => setTimeout(resolve, 150))

    const chips = wrapper.findAll('.sub-cat-chip').map(c => c.text())
    expect(chips.some(t => t.includes('表格要素提取规则'))).toBe(true)
    expect(chips.some(t => t.includes('账务数据提取规则'))).toBe(false)
    expect(toast.warning).toHaveBeenCalled()
  })
```

- [ ] **Step 4: 跑全量前端测试**

Run: `cd frontend && npx vitest run src/views/__tests__/RulesView.spec.ts src/views/__tests__/capabilityCenter.spec.ts`
Expected: 全部 PASS

- [ ] **Step 5: Commit**

```bash
git add frontend/src/views/__tests__/RulesView.spec.ts
git commit -m "test(rules): 账务提取并入数据提取的深链映射/状态分流/降级行为用例

Co-Authored-By: Claude <noreply@anthropic.com>"
```

---

## 收尾验证（全部任务完成后）

- [ ] `cd backend && python3 scripts/seed_page_modules.py` 已在目标环境执行（部署 runbook 强制项）
- [ ] 浏览器手验：规则引擎 tab 栏 = 报告分类/基金信息/数据提取/钩稽公式/公式编辑器（5 个）；数据提取 tab chip 行末尾出现「账务数据提取规则 (N)」；选中后标题/工具栏/表格/分页/增删改/导入导出与原账务 tab 一致；刷新后 chip 选择被记住
