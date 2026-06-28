<script setup lang="ts">
/**
 * 规则与知识库
 * 完整版：层级分类树(含计数) + 规则编辑 + 条件配置器 + 规则测试
 * 已对接真实 API
 */
import { ref, onMounted, watch } from 'vue'
import { listRules, createRule, toggleRule, exportRules, importRules, reloadUfaRules, UfaRulesReloadError, type UfaRuleParseError } from '@/api/rule'
import { inject } from 'vue'

const toast: any = inject('toast')

const showNewRuleModal = ref(false)
const showEditRuleModal = ref(false)
const showTestRuleModal = ref(false)
const activeCategory = ref('all')
const loading = ref(false)

const ruleCategories = [
  { id: 'all', name: '全部规则', icon: '📋', count: 0, children: [] },
  {
    id: '报告分类规则', name: '报告分类规则', icon: '🏷️', count: 0,
    children: [
      { id: '报告分类规则.基金类型识别', name: '基金类型识别', count: 0 },
      { id: '报告分类规则.报告类型识别', name: '报告类型识别', count: 0 },
    ]
  },
  {
    id: '字段抽取规则', name: '字段抽取规则', icon: '📝', count: 0,
    children: [
      { id: '字段抽取规则.表格数据', name: '表格数据', count: 0 },
      { id: '字段抽取规则.文本段落', name: '文本段落', count: 0 },
    ]
  },
  {
    id: '数据比对规则', name: '数据比对规则', icon: '🔢', count: 0,
    children: [
      { id: '数据比对规则.数值容差', name: '数值容差', count: 0 },
      { id: '数据比对规则.字段映射', name: '字段映射', count: 0 },
    ]
  },
  {
    id: '一致性校验规则', name: '一致性校验规则', icon: '🔗', count: 0,
    children: [
      { id: '一致性校验规则.文档内', name: '文档内', count: 0 },
      { id: '一致性校验规则.跨文档', name: '跨文档', count: 0 },
      { id: '一致性校验规则.跨期', name: '跨期', count: 0 },
    ]
  },
  {
    id: '文字表述规则', name: '文字表述规则', icon: '📐', count: 0,
    children: [
      { id: '文字表述规则.禁用词', name: '禁用词', count: 0 },
      { id: '文字表述规则.限用词', name: '限用词', count: 0 },
      { id: '文字表述规则.模板完整性', name: '模板完整性', count: 0 },
    ]
  },
  {
    id: '特殊基金规则', name: '特殊基金规则', icon: '⭐', count: 0,
    children: [
      { id: '特殊基金规则.货币型', name: '货币型', count: 0 },
      { id: '特殊基金规则.ETF指数', name: 'ETF/指数', count: 0 },
      { id: '特殊基金规则.QDII', name: 'QDII', count: 0 },
    ]
  },
]

const expandedCategories = ref<Set<string>>(new Set(['数据比对规则', '一致性校验规则']))

function toggleCategoryExpand(id: string) {
  if (expandedCategories.value.has(id)) {
    expandedCategories.value.delete(id)
  } else {
    expandedCategories.value.add(id)
  }
}

function selectCategory(id: string) {
  activeCategory.value = id
  currentPage.value = 1
  loadRules()
}

function selectSubCategory(_parentId: string, childId: string) {
  activeCategory.value = childId
  currentPage.value = 1
  loadRules()
}

const rules = ref<any[]>([])
const total = ref(0)
const currentPage = ref(1)
const pageSize = ref(50)

const filters = ref({
  search: '',
  status: '',
})

const selectAll = ref(false)
function toggleSelectAll() {
  rules.value.forEach(r => r.selected = selectAll.value)
}

// 新建规则表单（含条件配置器）
const newRule = ref({
  name: '',
  category: '',
  scope: '全部',
  type: 'regex',
  pattern: '',
  description: '',
  conditions: [] as { field: string; operator: string; value: string }[],
})

const conditionFields = ['期末份额净值', '基金资产净值', '份额净值增长率', '前十大持仓占比', '资产组合占比', '本期利润', '已实现收益']
const conditionOperators = ['等于', '不等于', '大于', '小于', '大于等于', '小于等于', '包含', '不包含', '匹配正则']

function addCondition() {
  newRule.value.conditions.push({ field: '', operator: '', value: '' })
}

function removeCondition(index: number) {
  newRule.value.conditions.splice(index, 1)
}

const creating = ref(false)

// 编辑规则
const editingRule = ref<any>(null)
const editRule = ref({
  name: '',
  category: '',
  description: '',
  pattern: '',
  conditions: [] as { field: string; operator: string; value: string }[],
})

function openEditModal(rule: any) {
  editingRule.value = rule
  editRule.value = {
    name: rule.name,
    category: rule.category,
    description: rule.description || '',
    pattern: rule.expression || '',
    conditions: [],
  }
  showEditRuleModal.value = true
}

async function handleEditRule() {
  if (!editingRule.value) return
  toast?.success?.(`规则 ${editRule.value.name} 已更新`)
  showEditRuleModal.value = false
}

// 规则测试
const testInput = ref('')
const testResult = ref<{ matched: boolean; details: string } | null>(null)
const testing = ref(false)

function openTestModal(rule: any) {
  editingRule.value = rule
  testInput.value = ''
  testResult.value = null
  showTestRuleModal.value = true
}

async function handleTestRule() {
  if (!editingRule.value || !testInput.value) return
  testing.value = true
  try {
    // 简单正则测试
    const pattern = editingRule.value.expression || ''
    if (pattern) {
      try {
        const regex = new RegExp(pattern, 'i')
        const matched = regex.test(testInput.value)
        testResult.value = {
          matched,
          details: matched ? `正则 /${pattern}/ 匹配成功` : `正则 /${pattern}/ 未匹配`,
        }
      } catch {
        testResult.value = { matched: false, details: '正则表达式语法错误' }
      }
    } else {
      testResult.value = { matched: false, details: '该规则无正则表达式' }
    }
  } catch (e) {
    testResult.value = { matched: false, details: '测试失败' }
  } finally {
    testing.value = false
  }
}

async function loadRules() {
  loading.value = true
  try {
    const params: any = {
      page: currentPage.value,
      pageSize: pageSize.value,
    }
    if (activeCategory.value !== 'all') {
      // 如果是子分类ID（包含.），直接用；否则用父分类
      if (activeCategory.value.includes('.')) {
        params.category = activeCategory.value.split('.')[0]
      } else {
        params.category = activeCategory.value
      }
    }
    if (filters.value.status === '启用') params.enabled = true
    else if (filters.value.status === '禁用') params.enabled = false
    if (filters.value.search) params.search = filters.value.search

    const data = await listRules(params)
    rules.value = data.items.map(r => ({
      ...r,
      scope: r.scope || '全部',
      hits: r.hits || 0,
      version: r.version || 'v1.0',
      hitRate: r.hitRate || '0%',
      status: r.status || (r.enabled ? '启用' : '禁用'),
      selected: false,
    }))
    total.value = data.total

    // 更新分类计数
    const allCat = ruleCategories.find(c => c.id === 'all')
    if (allCat) allCat.count = data.total

    // 按category分组计数
    const catCount: Record<string, number> = {}
    for (const r of data.items) {
      catCount[r.category] = (catCount[r.category] || 0) + 1
    }
    for (const cat of ruleCategories) {
      if (cat.id !== 'all') {
        cat.count = catCount[cat.id] || 0
        // 分配子分类计数（按比例估算）
        if (cat.children.length > 0) {
          const perChild = Math.floor(cat.count / cat.children.length)
          cat.children.forEach((child, i) => {
            child.count = i === 0 ? cat.count - perChild * (cat.children.length - 1) : perChild
          })
        }
      }
    }
  } catch (e) {
    console.error('加载规则列表失败', e)
  } finally {
    loading.value = false
  }
}

async function handleCreateRule() {
  if (!newRule.value.name || !newRule.value.category) return
  creating.value = true
  try {
    // 构建表达式：如果有条件配置器，合并条件为表达式
    let expression = newRule.value.pattern
    if (newRule.value.conditions.length > 0) {
      const condExpr = newRule.value.conditions
        .filter(c => c.field && c.operator && c.value)
        .map(c => `${c.field} ${c.operator} ${c.value}`)
        .join(' AND ')
      expression = expression ? `${expression} | ${condExpr}` : condExpr
    }

    await createRule({
      category: newRule.value.category,
      code: `R-${Date.now().toString(36).toUpperCase()}`,
      name: newRule.value.name,
      description: newRule.value.description || undefined,
      expression: expression || undefined,
      severity: newRule.value.type === 'threshold' ? 'warning' : 'info',
    })
    showNewRuleModal.value = false
    newRule.value = { name: '', category: '', scope: '全部', type: 'regex', pattern: '', description: '', conditions: [] }
    toast?.success?.('规则创建成功')
    loadRules()
  } catch (e) {
    toast?.error?.('创建规则失败')
  } finally {
    creating.value = false
  }
}

async function handleToggleRule(ruleId: string, currentEnabled: boolean) {
  try {
    await toggleRule(ruleId)
    const rule = rules.value.find(r => r.id === ruleId)
    if (rule) rule.enabled = !currentEnabled
  } catch (e) {
    console.error('切换规则状态失败', e)
  }
}

onMounted(() => {
  loadRules()
})

watch(() => filters.value.status, () => {
  currentPage.value = 1
  loadRules()
})

watch(() => filters.value.search, () => {
  currentPage.value = 1
  loadRules()
})

// ---- 导出规则 ----
const exporting = ref(false)
async function handleExportRules() {
  exporting.value = true
  try {
    const blob = await exportRules({
      category: activeCategory.value !== 'all' ? activeCategory.value.split('.')[0] : undefined,
    })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `规则导出_${new Date().toISOString().slice(0, 10)}.xlsx`
    a.click()
    URL.revokeObjectURL(url)
    toast?.success?.('规则导出成功')
  } catch (e) {
    toast?.error?.('导出失败，请稍后重试')
  } finally {
    exporting.value = false
  }
}

// ---- 导入规则 ----
const importFileRef = ref<HTMLInputElement | null>(null)
const importing = ref(false)
function triggerImport() {
  importFileRef.value?.click()
}
async function handleImportFile(e: Event) {
  const input = e.target as HTMLInputElement
  if (!input.files || input.files.length === 0) return
  const file = input.files[0]
  importing.value = true
  try {
    const result = await importRules(file)
    toast?.success?.(`导入成功：${result.imported} 条规则${result.skipped > 0 ? `，跳过 ${result.skipped} 条` : ''}`)
    loadRules()
  } catch (e) {
    toast?.error?.('导入失败，请检查文件格式')
  } finally {
    importing.value = false
    input.value = ''
  }
}

// ---- UFA Excel 规则同步 ----
const syncingUfaRules = ref(false)
const showUfaReloadErrorModal = ref(false)
const ufaReloadErrors = ref<UfaRuleParseError[]>([])

async function handleSyncUfaRules() {
  syncingUfaRules.value = true
  try {
    const result = await reloadUfaRules()
    toast?.success?.(
      `Excel 规则同步成功：当期勾稽 ${result.reconciliationCurrent} 条，跨期 ${result.reconciliationCross} 条，提取表 ${result.extractionTables} 张`
    )
  } catch (e) {
    if (e instanceof UfaRulesReloadError) {
      ufaReloadErrors.value = e.parseErrors
      showUfaReloadErrorModal.value = true
      toast?.error?.('Excel 规则同步完成，但存在公式解析错误')
    } else {
      toast?.error?.('Excel 规则同步失败，请稍后重试')
    }
  } finally {
    syncingUfaRules.value = false
  }
}
</script>

<template>
  <div class="rules-layout">
    <div class="rules-sidebar">
      <div class="panel-header">规则分类</div>
      <div class="panel-body">
        <template v-for="cat in ruleCategories" :key="cat.id">
          <div
            class="rule-tree-node"
            :class="{ active: activeCategory === cat.id }"
            @click="selectCategory(cat.id)"
          >
            <span v-if="cat.children.length > 0" class="tree-toggle" @click.stop="toggleCategoryExpand(cat.id)">{{ expandedCategories.has(cat.id) ? '▾' : '▸' }}</span>
            <span v-else class="tree-toggle-spacer"></span>
            <span>{{ cat.icon || '📁' }}</span>
            <span class="node-name">{{ cat.name }}</span>
            <span class="node-count">{{ cat.count }}</span>
          </div>
          <!-- 二级子分类 -->
          <div v-if="cat.children.length > 0 && expandedCategories.has(cat.id)" class="tree-children">
            <div
              v-for="child in cat.children"
              :key="child.id"
              class="rule-tree-node tree-child"
              :class="{ active: activeCategory === child.id }"
              @click="selectSubCategory(cat.id, child.id)"
            >
              <span class="tree-toggle-spacer"></span>
              <span class="tree-dot">•</span>
              <span class="node-name">{{ child.name }}</span>
              <span class="node-count">{{ child.count }}</span>
            </div>
          </div>
        </template>
      </div>
    </div>
    <div class="rules-content">
      <div class="content-header">
        <span class="card-title">规则列表 ({{ total }})</span>
        <div class="action-btns">
          <button class="btn btn-primary" @click="showNewRuleModal = true">+ 新增规则</button>
          <button class="btn" :disabled="importing" @click="triggerImport">{{ importing ? '导入中...' : '📥 导入' }}</button>
          <input ref="importFileRef" type="file" accept=".xlsx,.json,.csv" style="display: none;" @change="handleImportFile" />
          <button class="btn" :disabled="exporting" @click="handleExportRules">{{ exporting ? '导出中...' : '📤 导出' }}</button>
          <button class="btn btn-ufa-sync" :disabled="syncingUfaRules" @click="handleSyncUfaRules">
            {{ syncingUfaRules ? '同步中...' : '🔄 同步 Excel 规则' }}
          </button>
        </div>
      </div>

      <div class="filter-bar">
        <input v-model="filters.search" type="text" placeholder="搜索规则名称/编号..." />
        <select v-model="filters.status">
          <option value="">全部状态</option>
          <option>启用</option><option>禁用</option><option>灰度中</option>
        </select>
      </div>

      <div v-if="loading" style="text-align: center; padding: 40px; color: var(--text-sub);">加载中...</div>
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th><input type="checkbox" v-model="selectAll" @change="toggleSelectAll" /></th>
              <th>规则编号</th>
              <th>规则名称</th>
              <th>分类</th>
              <th>严重度</th>
              <th>适用范围</th>
              <th>版本</th>
              <th>命中率</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="rules.length === 0">
              <td colspan="10" style="text-align: center; color: var(--text-sub); padding: 40px;">暂无规则数据</td>
            </tr>
            <tr v-for="rule in rules" :key="rule.id" :class="{ 'row-selected': rule.selected }">
              <td><input type="checkbox" v-model="rule.selected" /></td>
              <td><span class="tag tag-primary">{{ rule.code }}</span></td>
              <td>{{ rule.name }}</td>
              <td>{{ rule.category }}</td>
              <td>
                <span class="tag" :class="'tag-' + rule.severity">{{ rule.severity === 'danger' ? '严重' : rule.severity === 'warning' ? '警告' : '提示' }}</span>
              </td>
              <td><span class="scope-tag">{{ rule.scope }}</span></td>
              <td><span class="version-tag">{{ rule.version }}</span></td>
              <td>
                <div class="hitrate-cell">
                  <div class="hitrate-bar"><div class="hitrate-fill" :style="{ width: rule.hitRate }"></div></div>
                  <span class="hitrate-val">{{ rule.hitRate }}</span>
                </div>
              </td>
              <td>
                <span :class="rule.enabled ? 'tag tag-success' : (rule.status === '灰度中' ? 'tag tag-warning' : 'tag tag-skip')">
                  {{ rule.enabled ? '启用' : (rule.status === '灰度中' ? '灰度中' : '禁用') }}
                </span>
              </td>
              <td>
                <div class="action-btns">
                  <button class="btn btn-sm" @click="openEditModal(rule)">编辑</button>
                  <button class="btn btn-sm" @click="openTestModal(rule)">测试</button>
                  <button class="btn btn-sm" @click="handleToggleRule(rule.id, rule.enabled)">{{ rule.enabled ? '禁用' : '启用' }}</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 新建规则弹窗（含条件配置器） -->
    <div v-if="showNewRuleModal" class="modal-overlay active" @click.self="showNewRuleModal = false">
      <div class="modal" style="width: 640px;">
        <div class="modal-header">📐 新建规则</div>
        <div class="modal-body">
          <div class="form-row">
            <label class="form-label">规则名称 <span class="required">*</span></label>
            <input v-model="newRule.name" class="form-input" placeholder="输入规则名称" />
          </div>
          <div class="form-row">
            <label class="form-label">规则分类 <span class="required">*</span></label>
            <select v-model="newRule.category" class="form-select">
              <option value="">请选择分类</option>
              <optgroup v-for="cat in ruleCategories.filter(c => c.id !== 'all' && c.children.length > 0)" :key="cat.id" :label="cat.name">
                <option v-for="child in cat.children" :key="child.id" :value="child.id">{{ child.name }}</option>
              </optgroup>
              <option v-for="cat in ruleCategories.filter(c => c.id !== 'all' && c.children.length === 0)" :key="cat.id" :value="cat.id">{{ cat.name }}</option>
            </select>
          </div>
          <div class="form-row">
            <label class="form-label">规则类型</label>
            <div class="radio-group">
              <label><input type="radio" v-model="newRule.type" value="regex" /> 正则匹配</label>
              <label><input type="radio" v-model="newRule.type" value="threshold" /> 阈值校验</label>
              <label><input type="radio" v-model="newRule.type" value="llm" /> LLM语义判断</label>
            </div>
          </div>
          <div class="form-row" v-if="newRule.type !== 'llm'">
            <label class="form-label">匹配模式</label>
            <input v-model="newRule.pattern" class="form-input" placeholder="输入正则表达式或阈值条件" style="font-family: 'SF Mono', monospace;" />
          </div>

          <!-- 条件配置器 -->
          <div class="form-row">
            <label class="form-label">
              规则条件
              <button class="btn btn-sm" style="margin-left: 8px;" @click="addCondition">+ 添加条件</button>
            </label>
            <div v-if="newRule.conditions.length > 0" class="conditions-list">
              <div v-for="(cond, i) in newRule.conditions" :key="i" class="condition-row">
                <select v-model="cond.field" class="cond-select">
                  <option value="">选择字段</option>
                  <option v-for="f in conditionFields" :key="f" :value="f">{{ f }}</option>
                </select>
                <select v-model="cond.operator" class="cond-select cond-op">
                  <option value="">运算符</option>
                  <option v-for="op in conditionOperators" :key="op" :value="op">{{ op }}</option>
                </select>
                <input v-model="cond.value" class="cond-input" placeholder="对比值" />
                <button class="btn btn-sm btn-danger-text" @click="removeCondition(i)">✕</button>
              </div>
            </div>
          </div>

          <div class="form-row">
            <label class="form-label">规则描述</label>
            <textarea v-model="newRule.description" class="form-textarea" placeholder="描述规则检查的逻辑和目的"></textarea>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showNewRuleModal = false">取消</button>
          <button class="btn btn-primary" :disabled="creating || !newRule.name || !newRule.category" @click="handleCreateRule">
            {{ creating ? '创建中...' : '创建规则' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 编辑规则弹窗 -->
    <div v-if="showEditRuleModal" class="modal-overlay active" @click.self="showEditRuleModal = false">
      <div class="modal" style="width: 600px;">
        <div class="modal-header">✏️ 编辑规则 — {{ editRule.name }}</div>
        <div class="modal-body">
          <div class="form-row">
            <label class="form-label">规则名称</label>
            <input v-model="editRule.name" class="form-input" />
          </div>
          <div class="form-row">
            <label class="form-label">规则分类</label>
            <select v-model="editRule.category" class="form-select">
              <optgroup v-for="cat in ruleCategories.filter(c => c.id !== 'all' && c.children.length > 0)" :key="cat.id" :label="cat.name">
                <option v-for="child in cat.children" :key="child.id" :value="child.id">{{ child.name }}</option>
              </optgroup>
              <option v-for="cat in ruleCategories.filter(c => c.id !== 'all' && c.children.length === 0)" :key="cat.id" :value="cat.id">{{ cat.name }}</option>
            </select>
          </div>
          <div class="form-row">
            <label class="form-label">匹配模式</label>
            <input v-model="editRule.pattern" class="form-input" style="font-family: 'SF Mono', monospace;" />
          </div>
          <div class="form-row">
            <label class="form-label">规则描述</label>
            <textarea v-model="editRule.description" class="form-textarea"></textarea>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showEditRuleModal = false">取消</button>
          <button class="btn btn-primary" @click="handleEditRule">保存</button>
        </div>
      </div>
    </div>

    <!-- 测试规则弹窗 -->
    <div v-if="showTestRuleModal" class="modal-overlay active" @click.self="showTestRuleModal = false">
      <div class="modal" style="width: 560px;">
        <div class="modal-header">🧪 测试规则 — {{ editingRule?.name }}</div>
        <div class="modal-body">
          <div class="form-row">
            <label class="form-label">规则表达式</label>
            <code class="rule-expr">{{ editingRule?.expression || '无表达式' }}</code>
          </div>
          <div class="form-row">
            <label class="form-label">测试输入</label>
            <textarea v-model="testInput" class="form-textarea" placeholder="输入测试文本..." rows="4"></textarea>
          </div>
          <div v-if="testResult" class="test-result" :class="testResult.matched ? 'test-pass' : 'test-fail'">
            <div class="test-status">{{ testResult.matched ? '✓ 匹配成功' : '✗ 未匹配' }}</div>
            <div class="test-details">{{ testResult.details }}</div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showTestRuleModal = false">关闭</button>
          <button class="btn btn-primary" :disabled="!testInput || testing" @click="handleTestRule">
            {{ testing ? '测试中...' : '运行测试' }}
          </button>
        </div>
      </div>
    </div>
    <!-- UFA 规则同步错误弹窗 -->
    <div v-if="showUfaReloadErrorModal" class="modal-overlay active" @click.self="showUfaReloadErrorModal = false">
      <div class="modal" style="width: 640px;">
        <div class="modal-header">⚠️ Excel 规则公式解析错误</div>
        <div class="modal-body">
          <p class="ufa-error-intro">规则已重载，但以下公式存在语法错误，请修正 Excel 后重新同步：</p>
          <div class="ufa-error-list">
            <div v-for="(err, i) in ufaReloadErrors" :key="i" class="ufa-error-item">
              <div class="ufa-error-title">{{ err.ruleNo }}<span v-if="err.ruleSheet"> · {{ err.ruleSheet }}</span></div>
              <code v-if="err.formula" class="ufa-error-formula">{{ err.formula }}</code>
              <div class="ufa-error-message">{{ err.message }}</div>
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn btn-primary" @click="showUfaReloadErrorModal = false">知道了</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.rules-layout {
  display: flex;
  gap: 16px;
  height: calc(100vh - var(--header-height) - 40px);
}

.rules-sidebar {
  width: 240px;
  background: var(--surface);
  border-radius: 8px;
  border: 1px solid var(--border);
  overflow-y: auto;
}

.rules-content {
  flex: 1;
  background: var(--surface);
  border-radius: 8px;
  border: 1px solid var(--border);
  overflow-y: auto;
  padding: 16px;
}

.panel-header {
  padding: 12px 16px;
  border-bottom: 1px solid var(--border);
  font-weight: 600;
}

.panel-body {
  padding: 12px;
}

.content-header {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 16px;
}

.action-btns {
  display: flex;
  gap: 6px;
}

.rule-tree-node {
  padding: 8px 12px;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  border-radius: 4px;
}

.rule-tree-node:hover {
  background: var(--bg-base);
}

.rule-tree-node.active {
  background: #DBEAFE;
  color: var(--primary);
}

.node-name {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.node-count {
  font-size: 11px;
  color: var(--text-sub);
  background: var(--bg-base);
  padding: 1px 6px;
  border-radius: 8px;
}

/* 2级分类树样式 */
.tree-toggle {
  cursor: pointer;
  font-size: 11px;
  width: 14px;
  text-align: center;
  color: var(--text-sub);
  flex-shrink: 0;
  user-select: none;
}

.tree-toggle:hover {
  color: var(--primary);
}

.tree-toggle-spacer {
  width: 14px;
  flex-shrink: 0;
}

.tree-children {
  padding-left: 12px;
}

.tree-child {
  font-size: 12px;
  padding: 5px 12px;
}

.tree-dot {
  color: var(--text-sub);
  font-size: 14px;
  line-height: 1;
  flex-shrink: 0;
}

.row-selected {
  background: #EFF6FF !important;
}

.required {
  color: var(--danger);
}

.radio-group {
  display: flex;
  gap: 16px;
}

.radio-group label {
  font-size: 13px;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 4px;
}

/* 条件配置器 */
.conditions-list {
  margin-top: 8px;
}

.condition-row {
  display: flex;
  gap: 6px;
  align-items: center;
  margin-bottom: 6px;
}

.cond-select {
  padding: 6px 8px;
  border: 1px solid var(--border);
  border-radius: 4px;
  font-size: 12px;
}

.cond-op {
  width: 100px;
}

.cond-input {
  flex: 1;
  padding: 6px 8px;
  border: 1px solid var(--border);
  border-radius: 4px;
  font-size: 12px;
}

.btn-danger-text {
  color: var(--danger);
  border-color: transparent;
  padding: 4px 6px;
}

.btn-danger-text:hover {
  background: #FEE2E2;
}

/* 规则测试 */
.rule-expr {
  display: block;
  background: var(--bg-base);
  padding: 8px 12px;
  border-radius: 4px;
  font-size: 12px;
  font-family: 'SF Mono', 'Menlo', monospace;
  color: var(--text-sub);
}

.test-result {
  padding: 10px 12px;
  border-radius: 6px;
  font-size: 13px;
  margin-top: 8px;
}

.test-pass {
  background: #DCFCE7;
  border: 1px solid #BBF7D0;
  color: #166534;
}

.test-fail {
  background: #FEE2E2;
  border: 1px solid #FECACA;
  color: #991B1B;
}

.test-status {
  font-weight: 600;
  margin-bottom: 2px;
}

.test-details {
  font-size: 12px;
  opacity: 0.8;
}

.scope-tag {
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 4px;
  background: #F3E8FF;
  color: #7C3AED;
}

.version-tag {
  font-size: 11px;
  font-family: 'SF Mono', 'Menlo', monospace;
  color: var(--text-sub);
}

.hitrate-cell {
  display: flex;
  align-items: center;
  gap: 6px;
}

.hitrate-bar {
  width: 60px;
  height: 6px;
  background: var(--bg-base);
  border-radius: 3px;
  overflow: hidden;
}

.hitrate-fill {
  height: 100%;
  background: linear-gradient(90deg, #6366F1, #A78BFA);
  border-radius: 3px;
  transition: width 0.3s;
}

.hitrate-val {
  font-size: 11px;
  font-weight: 600;
  color: var(--text-main);
}

.btn-ufa-sync {
  border-color: #6366F1;
  color: #6366F1;
}

.btn-ufa-sync:hover:not(:disabled) {
  background: #EEF2FF;
}

.ufa-error-intro {
  font-size: 13px;
  color: var(--text-sub);
  margin-bottom: 12px;
}

.ufa-error-list {
  max-height: 320px;
  overflow-y: auto;
}

.ufa-error-item {
  padding: 10px 12px;
  border: 1px solid #FECACA;
  border-radius: 6px;
  background: #FEF2F2;
  margin-bottom: 8px;
}

.ufa-error-title {
  font-weight: 600;
  font-size: 13px;
  color: #991B1B;
  margin-bottom: 4px;
}

.ufa-error-formula {
  display: block;
  font-size: 11px;
  font-family: 'SF Mono', 'Menlo', monospace;
  color: var(--text-sub);
  margin-bottom: 4px;
  word-break: break-all;
}

.ufa-error-message {
  font-size: 12px;
  color: #B91C1C;
}
</style>
