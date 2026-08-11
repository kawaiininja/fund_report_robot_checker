<script setup lang="ts">
/**
 * 规则引擎（钩稽引擎）
 * 布局参照知识库管理页：顶部 tab-bar 横向标签 + 下方 card 内容区。
 * 仅保留三个核心模块：报告分类 | 数据提取 | 钩稽公式
 */
import { ref, onMounted, watch, computed } from 'vue'
import {
  createRule, toggleRule, exportRules, importRules,
  listUnifiedRules, getRuleCategories, getUnifiedRuleDetail,
  listRuleVersions, rollbackRule, listRuleApprovals,
  testRule,
  type UnifiedRule, type RuleCategoryNode, type UnifiedRuleDetail,
  type RuleVersion, type RuleApproval,
} from '@/api/rule'
import { listFundInfoSheets, listFundInfo, addFundInfoRow, updateFundInfoRow, deleteFundInfoRow, exportFundInfoSheet, importFundInfoRows } from '@/api/fundInfo'
import type { FundInfoSheet } from '@/api/fundInfo'
import { listExtractionRuleSheets, listExtractionRules, addExtractionRuleRow, updateExtractionRuleRow, deleteExtractionRuleRow, exportExtractionRuleSheet, importExtractionRuleRows } from '@/api/extractionRules'
import type { ExtractionRuleSheet } from '@/api/extractionRules'
import { listReconRuleSheets, listReconRules, addReconRuleRow, updateReconRuleRow, deleteReconRuleRow, exportReconRuleSheet, importReconRuleRows } from '@/api/reconRules'
import type { ReconRuleSheet } from '@/api/reconRules'
import { listAccountRuleSheets, listAccountRules, addAccountRuleRow, updateAccountRuleRow, deleteAccountRuleRow, exportAccountRuleSheet, importAccountRuleRows } from '@/api/accountExtractionRules'
import type { AccountRuleSheet } from '@/api/accountExtractionRules'
import { getDraft, upsertDraft, deleteDraft, extractConflictError } from '@/api/pageConfig'
import { usePageConfig } from '@/composables/usePageConfig'
import { useQuickPagination } from '@/composables/useQuickPagination'
import { useRoute } from 'vue-router'
import { debounce } from '@/utils/debounce'
import { inject } from 'vue'
import FormulaEditorView from './FormulaEditorView.vue'

const toast: any = inject('toast')
const route = useRoute()

const {
  tabMeta,
  loadPageModules,
  loadPageStates,
  bindStateToConfig,
  isHydrating,
} = usePageConfig('rules_engine')

// ============ Tab 配置：报告分类 | 基金信息 | 数据提取 | 钩稽公式 ============
type TabKey = 'classification' | 'fundInfo' | 'extraction' | 'reconciliation' | string
type RuleTabKey = 'classification' | string

const FALLBACK_TAB_META: Record<string, { label: string; icon: string; ruleKind?: string }> = {
  classification: { label: '报告分类', icon: '🏷️', ruleKind: 'classification' },
  fundInfo: { label: '基金信息', icon: '📊' },
  extraction: { label: '数据提取', icon: '📝' },
  reconciliation: { label: '钩稽公式', icon: '🔗', ruleKind: 'reconciliation' },
  formulaEditor: { label: '公式编辑器', icon: '🧮' },
}
const FORMULA_EDITOR_TAB_META = { label: '公式编辑器', icon: '🧮' }
const activeTab = ref<string>('classification')

// 公式编辑器是前端固定功能页（非后端模块配置），始终插入到「钩稽公式」右侧
function withFormulaEditorTab(meta: Record<string, { label: string; icon: string; ruleKind?: string }>) {
  const result: Record<string, { label: string; icon: string; ruleKind?: string }> = {}
  for (const [key, value] of Object.entries(meta)) {
    if (key === 'formulaEditor') continue
    result[key] = value
    if (key === 'reconciliation') {
      result.formulaEditor = FORMULA_EDITOR_TAB_META
    }
  }
  if (!result.formulaEditor) {
    result.formulaEditor = FORMULA_EDITOR_TAB_META
  }
  return result
}

const showNewRuleModal = ref(false)
const showEditRuleModal = ref(false)
const showTestRuleModal = ref(false)
const loading = ref(false)

// 分类树：动态加载（接口失败时用本地 fallback 保底），仅保留三个核心分类
const FALLBACK_CATEGORIES: RuleCategoryNode[] = [
  { id: 'all', code: 'all', name: '全部规则', icon: '📋', ruleKind: null, sortOrder: 0, count: 0, children: [] },
  { id: '报告分类规则', code: '报告分类规则', name: '报告分类规则', icon: '🏷️', ruleKind: 'classification', sortOrder: 1, count: 0, children: [
    { id: '报告分类规则.基金类型识别', code: '报告分类规则.基金类型识别', name: '基金类型识别', icon: null, ruleKind: 'classification', sortOrder: 1, count: 0, children: [] },
    { id: '报告分类规则.报告类型识别', code: '报告分类规则.报告类型识别', name: '报告类型识别', icon: null, ruleKind: 'classification', sortOrder: 2, count: 0, children: [] },
  ]},
]

const ruleCategories = ref<RuleCategoryNode[]>(FALLBACK_CATEGORIES)

// 二级分类筛选（当前 tab 内）
const activeSubCategory = ref<string>('')

function selectSubCategory(code: string) {
  activeSubCategory.value = activeSubCategory.value === code ? '' : code
  currentPage.value = 1
  loadRules()
}

// 当前 tab 对应的二级分类列表
function currentSubCategories(): RuleCategoryNode[] {
  const meta = tabMeta.value[activeTab.value as RuleTabKey]
  const tabRuleKind = meta?.ruleKind
  if (!tabRuleKind) return []
  const parent = ruleCategories.value.find(c => c.ruleKind === tabRuleKind)
  return parent?.children || []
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
  rules.value.forEach(r => { r.selected = selectAll.value })
}

// 新建规则表单（含条件配置器）
const newRuleDraftVersion = ref(0)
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
const editingDetail = ref<UnifiedRuleDetail | null>(null)
const loadingDetail = ref(false)

const editRuleDraftVersion = ref(0)

const editRule = ref({
  name: '',
  category: '',
  description: '',
  pattern: '',
  conditions: [] as { field: string; operator: string; value: string }[],
  reportType: '',
  tableName: '',
  totalCols: '',
  itemCol: 'A',
  dataStartCol: 'B',
  itemStartRow: 1,
  columnNames: '',
  splitCol: '',
  splitKeyword: '',
  classifyTarget: '',
  keywords: '',
  outputValue: '',
  productionEnabled: false,
})

async function openEditModal(rule: any) {
  editingRule.value = rule
  loadingDetail.value = true
  showEditRuleModal.value = true
  editRule.value = {
    name: rule.name,
    category: rule.categoryCode || rule.category || '',
    description: rule.description || '',
    pattern: rule.engineRef || rule.expression || '',
    conditions: [],
    reportType: '', tableName: '', totalCols: '', itemCol: 'A', dataStartCol: 'B',
    itemStartRow: 1, columnNames: '', splitCol: '', splitKeyword: '',
    classifyTarget: '', keywords: '', outputValue: '', productionEnabled: false,
  }
  try {
    const detail = await getUnifiedRuleDetail(rule.id)
    editingDetail.value = detail
    if (detail.classificationDetail) {
      const cls = detail.classificationDetail
      editRule.value.classifyTarget = cls.classifyTarget || ''
      editRule.value.keywords = cls.keywords.join(', ')
      editRule.value.outputValue = cls.outputValue || ''
      editRule.value.productionEnabled = cls.productionEnabled
    }

    try {
      const draft = await getDraft('rule_forms', { draftType: 'edit_rule', targetId: rule.id })
      if (draft && draft.draftData) {
        editRule.value = { ...editRule.value, ...(draft.draftData as any) }
        if (!editRule.value.conditions) editRule.value.conditions = []
        editRuleDraftVersion.value = draft.version
        toast?.success?.('已恢复未提交的编辑规则草稿')
      } else {
        editRuleDraftVersion.value = 0
      }
    } catch (e) {
      console.warn('Failed to load edit rule draft', e)
      editRuleDraftVersion.value = 0
    }

  } catch (e) {
    console.warn('加载规则详情失败', e)
    editingDetail.value = null
  } finally {
    loadingDetail.value = false
  }
}

const saveEditRuleDraft = debounce(async () => {
  if (!showEditRuleModal.value || !editingRule.value) return
  try {
    const res = await upsertDraft('rule_forms', {
      pageKey: 'rules_engine',
      draftType: 'edit_rule',
      targetId: editingRule.value.id,
      draftData: editRule.value,
      version: editRuleDraftVersion.value
    })
    editRuleDraftVersion.value = res.version
  } catch (e: any) {
    const conflict = extractConflictError(e)
    if (conflict) {
      const confirmOverwrite = window.confirm(
        '当前修改的规则草稿已被其它会话更新。是否覆盖服务端的修改？\n\n点击【确定】将用本地修改覆盖服务端；\n点击【取消】将放弃本地修改，载入服务端最新草稿。'
      )
      if (confirmOverwrite) {
        try {
          const latest = await getDraft('rule_forms', {
            draftType: 'edit_rule',
            targetId: editingRule.value.id,
            pageKey: 'rules_engine'
          })
          if (latest) {
            editRuleDraftVersion.value = latest.version
            const retryRes = await upsertDraft('rule_forms', {
              pageKey: 'rules_engine',
              draftType: 'edit_rule',
              targetId: editingRule.value.id,
              draftData: editRule.value,
              version: latest.version
            })
            editRuleDraftVersion.value = retryRes.version
            toast?.success?.('已成功覆盖服务端草稿')
          }
        } catch (err) {
          console.error('Failed to overwrite draft', err)
        }
      } else {
        try {
          const latest = await getDraft('rule_forms', {
            draftType: 'edit_rule',
            targetId: editingRule.value.id,
            pageKey: 'rules_engine'
          })
          if (latest) {
            editRuleDraftVersion.value = latest.version
            editRule.value = { ...editRule.value, ...(latest.draftData as any) }
            toast?.success?.('已载入服务端最新草稿')
          }
        } catch (err) {
          console.error('Failed to reload draft', err)
        }
      }
    } else {
      console.warn('Failed to save edit rule draft', e)
    }
  }
}, 1000)

watch(editRule, () => {
  if (showEditRuleModal.value) saveEditRuleDraft()
}, { deep: true })

async function cancelEditRule() {
  showEditRuleModal.value = false
  if (editingRule.value) {
    await deleteDraft('rule_forms', { draftType: 'edit_rule', targetId: editingRule.value.id }).catch(() => {})
  }
  editRuleDraftVersion.value = 0
}

async function handleEditRule() {
  if (!editingRule.value) return
  toast?.success?.(`规则 ${editRule.value.name} 已更新`)
  showEditRuleModal.value = false
  await deleteDraft('rule_forms', { draftType: 'edit_rule', targetId: editingRule.value.id }).catch(() => {})
  editRuleDraftVersion.value = 0
}

// ---- 版本历史 ----
const showVersionModal = ref(false)
const versionHistory = ref<RuleVersion[]>([])
const approvalHistory = ref<RuleApproval[]>([])
const loadingVersions = ref(false)
const rollbackReason = ref('')
const rollbackTargetVersion = ref<RuleVersion | null>(null)
const rollingBack = ref(false)

async function openVersionModal(rule: any) {
  editingRule.value = rule
  showVersionModal.value = true
  loadingVersions.value = true
  versionHistory.value = []
  approvalHistory.value = []
  rollbackReason.value = ''
  rollbackTargetVersion.value = null
  try {
    const [versions, approvals] = await Promise.all([
      listRuleVersions(rule.id),
      listRuleApprovals(rule.id).catch(() => []),
    ])
    versionHistory.value = versions.versions
    approvalHistory.value = approvals
  } catch (e) {
    console.warn('加载版本历史失败', e)
  } finally {
    loadingVersions.value = false
  }
}

async function handleRollback() {
  if (!editingRule.value || !rollbackTargetVersion.value || !rollbackReason.value.trim()) return
  rollingBack.value = true
  try {
    await rollbackRule(editingRule.value.id, rollbackTargetVersion.value.id, rollbackReason.value)
    toast?.success?.(`已回滚到 v${rollbackTargetVersion.value.versionNo}`)
    showVersionModal.value = false
    loadRules()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail?.message || '回滚失败')
  } finally {
    rollingBack.value = false
  }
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
    const result = await testRule(editingRule.value.id, {
      sections: [{ id: 'test', content: testInput.value }],
    })
    const matched = result.issueCandidates.length > 0
    testResult.value = {
      matched,
      details: matched
        ? `命中 ${result.issueCandidates.length} 处：${result.issueCandidates.map(i => i.title).join('; ')}`
        : `未命中（status=${result.status}, hash=${result.resultHash}）`,
    }
  } catch (e: any) {
    testResult.value = {
      matched: false,
      details: e?.response?.data?.detail?.message || '测试失败',
    }
  } finally {
    testing.value = false
  }
}

async function loadRules() {
  // 基金信息 tab 不走规则列表逻辑
  if (activeTab.value === 'fundInfo') {
    loadFundInfo()
    return
  }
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
  // 钩稽公式 tab 不走规则列表逻辑（改为展示勾稽规则表 Excel）
  if (activeTab.value === 'reconciliation') {
    loadReconRules()
    return
  }
  // 公式编辑器 tab 为独立功能组件，不走规则列表逻辑
  if (activeTab.value === 'formulaEditor') {
    return
  }
  loading.value = true
  try {
    const params: any = {
      page: currentPage.value,
      pageSize: pageSize.value,
      ruleKind: tabMeta.value[activeTab.value as RuleTabKey]?.ruleKind,
    }
    if (activeSubCategory.value) {
      params.categoryCode = activeSubCategory.value
    }
    if (filters.value.search.trim()) {
      params.search = filters.value.search.trim()
    }
    if (filters.value.status === '启用') params.enabled = true
    else if (filters.value.status === '禁用') params.enabled = false

    const data = await listUnifiedRules(params)
    rules.value = data.items.map((r: UnifiedRule) => ({
      ...r,
      category: r.categoryCode || r.ruleKind || '-',
      scope: '全部',
      hits: 0,
      version: r.currentVersionId ? `v${r.currentVersionId.slice(0, 4)}` : 'v1.0',
      hitRate: '0%',
      status: r.enabled ? '启用' : '禁用',
      expression: r.engineRef,
      selected: false,
    }))
    total.value = data.total
  } catch (e) {
    console.error('加载规则列表失败', e)
  } finally {
    loading.value = false
  }
}

async function loadCategoryTree() {
  try {
    const tree = await getRuleCategories()
    const allNode: RuleCategoryNode = {
      id: 'all', code: 'all', name: '全部规则', icon: '📋',
      ruleKind: null, sortOrder: 0, count: tree.total, children: [],
    }
    // 硬切：统一分类树仅 classification（提取/勾稽走独立 Tab）
    const filteredNodes = (tree.nodes || []).filter(n => n.ruleKind === 'classification')
    ruleCategories.value = [allNode, ...filteredNodes]
  } catch (e) {
    console.warn('分类树加载失败，使用本地 fallback', e)
    ruleCategories.value = FALLBACK_CATEGORIES
  }
}

watch(showNewRuleModal, async (newVal) => {
  if (newVal) {
    try {
      const draft = await getDraft('rule_forms', { draftType: 'new_rule' })
      if (draft && draft.draftData) {
        newRule.value = { ...newRule.value, ...(draft.draftData as any) }
        if (!newRule.value.conditions) newRule.value.conditions = []
        newRuleDraftVersion.value = draft.version
        toast?.success?.('已恢复未提交的新建规则草稿')
      }
    } catch (e) {
      console.warn('Failed to load new rule draft', e)
    }
  }
})

const saveNewRuleDraft = debounce(async () => {
  if (!showNewRuleModal.value) return
  try {
    const res = await upsertDraft('rule_forms', {
      pageKey: 'rules_engine',
      draftType: 'new_rule',
      draftData: newRule.value,
      version: newRuleDraftVersion.value
    })
    newRuleDraftVersion.value = res.version
  } catch (e: any) {
    const conflict = extractConflictError(e)
    if (conflict) {
      const confirmOverwrite = window.confirm(
        '当前修改的规则草稿已被其它会话更新。是否覆盖服务端的修改？\n\n点击【确定】将用本地修改覆盖服务端；\n点击【取消】将放弃本地修改，载入服务端最新草稿。'
      )
      if (confirmOverwrite) {
        try {
          const latest = await getDraft('rule_forms', {
            draftType: 'new_rule',
            pageKey: 'rules_engine'
          })
          if (latest) {
            newRuleDraftVersion.value = latest.version
            const retryRes = await upsertDraft('rule_forms', {
              pageKey: 'rules_engine',
              draftType: 'new_rule',
              draftData: newRule.value,
              version: latest.version
            })
            newRuleDraftVersion.value = retryRes.version
            toast?.success?.('已成功覆盖服务端草稿')
          }
        } catch (err) {
          console.error('Failed to overwrite draft', err)
        }
      } else {
        try {
          const latest = await getDraft('rule_forms', {
            draftType: 'new_rule',
            pageKey: 'rules_engine'
          })
          if (latest) {
            newRuleDraftVersion.value = latest.version
            newRule.value = { ...newRule.value, ...(latest.draftData as any) }
            toast?.success?.('已载入服务端最新草稿')
          }
        } catch (err) {
          console.error('Failed to reload draft', err)
        }
      }
    } else {
      console.warn('Failed to save new rule draft', e)
    }
  }
}, 1000)

watch(newRule, () => {
  if (showNewRuleModal.value) saveNewRuleDraft()
}, { deep: true })

async function cancelNewRule() {
  showNewRuleModal.value = false
  newRule.value = { name: '', category: '', scope: '全部', type: 'regex', pattern: '', description: '', conditions: [] }
  await deleteDraft('rule_forms', { draftType: 'new_rule' }).catch(() => {})
  newRuleDraftVersion.value = 0
}

async function handleCreateRule() {
  if (!newRule.value.name || !newRule.value.category) return
  creating.value = true
  try {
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
    await deleteDraft('rule_forms', { draftType: 'new_rule' }).catch(() => {})
    newRuleDraftVersion.value = 0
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

// ============ 基金信息模块（读取 docs/rule_engine/基金信息表.xlsx） ============
const fundInfoSheets = ref<FundInfoSheet[]>([])
const fundInfoActiveSheet = ref('基金类别信息')
const fundInfoHeaders = ref<string[]>([])
const fundInfoRows = ref<Record<string, string>[]>([])
const fundInfoTotal = ref(0)
const fundInfoPage = ref(1)
const fundInfoPageSize = 20
const fundInfoLoading = ref(false)
const fundInfoError = ref('')
const fundInfoSearch = ref('')
const fundInfoReportType = ref('')

async function loadFundInfoSheets() {
  try {
    const data = await listFundInfoSheets()
    fundInfoSheets.value = data.sheets || []
  } catch (e) {
    console.warn('加载基金信息 sheet 列表失败', e)
    fundInfoSheets.value = []
  }
}

async function loadFundInfo() {
  fundInfoLoading.value = true
  fundInfoError.value = ''
  try {
    const data = await listFundInfo({
      sheet: fundInfoActiveSheet.value,
      page: fundInfoPage.value,
      pageSize: fundInfoPageSize,
      search: fundInfoSearch.value || undefined,
      reportType: fundInfoReportType.value || undefined,
    })
    fundInfoHeaders.value = data.headers || []
    fundInfoRows.value = data.items || []
    fundInfoTotal.value = data.total || 0
  } catch (e: any) {
    fundInfoError.value = e?.response?.data?.detail || '加载基金信息失败，请稍后重试'
  } finally {
    fundInfoLoading.value = false
  }
}

function handleFundInfoSheetChange() {
  fundInfoPage.value = 1
  fundInfoSearch.value = ''
  fundInfoReportType.value = ''
  loadFundInfo()
}

function handleFundInfoSheetChip(name: string) {
  fundInfoActiveSheet.value = name
  handleFundInfoSheetChange()
}

function handleFundInfoSearch() {
  fundInfoPage.value = 1
  loadFundInfo()
}

function handleFundInfoReportTypeChange() {
  fundInfoPage.value = 1
  loadFundInfo()
}

const {
  totalPages: fundInfoTotalPages,
  pageNumbers: fundInfoPageNumbers,
  goToPage: goToFundInfoPage,
  handleGap: handleFundInfoPageGap,
} = useQuickPagination({
  total: fundInfoTotal,
  currentPage: fundInfoPage,
  pageSize: fundInfoPageSize,
  loading: fundInfoLoading,
  onLoad: () => loadFundInfo(),
})

// 基金信息 CRUD
const showFundInfoEditModal = ref(false)
const fundInfoEditMode = ref<'add' | 'edit'>('add')
const fundInfoEditingRow = ref<Record<string, string>>({})
const fundInfoEditingIndex = ref('')
const fundInfoSubmitting = ref(false)

const showFundInfoDeleteModal = ref(false)
const fundInfoDeletingIndex = ref('')
const fundInfoDeletingRow = ref<Record<string, string> | null>(null)
const fundInfoDeleting = ref(false)

const fundInfoImporting = ref(false)
const fundInfoFileInput = ref<HTMLInputElement | null>(null)

function openFundInfoAddModal() {
  fundInfoEditMode.value = 'add'
  fundInfoEditingRow.value = {}
  fundInfoHeaders.value.forEach(h => {
    if (h === '报告类型' && fundInfoReportType.value) {
      fundInfoEditingRow.value[h] = fundInfoReportType.value
    } else {
      fundInfoEditingRow.value[h] = ''
    }
  })
  fundInfoEditingIndex.value = ''
  showFundInfoEditModal.value = true
}

function openFundInfoEditModal(row: Record<string, string>, recordId: string) {
  fundInfoEditMode.value = 'edit'
  fundInfoEditingRow.value = { ...row }
  fundInfoEditingIndex.value = recordId
  showFundInfoEditModal.value = true
}

async function handleFundInfoSubmit() {
  fundInfoSubmitting.value = true
  try {
    if (fundInfoEditMode.value === 'add') {
      await addFundInfoRow(fundInfoActiveSheet.value, fundInfoEditingRow.value)
      toast?.success?.('新增成功')
    } else {
      await updateFundInfoRow(fundInfoActiveSheet.value, fundInfoEditingIndex.value, fundInfoEditingRow.value)
      toast?.success?.('更新成功')
    }
    showFundInfoEditModal.value = false
    loadFundInfo()
    loadFundInfoSheets()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail || '操作失败')
  } finally {
    fundInfoSubmitting.value = false
  }
}

function openFundInfoDeleteModal(row: Record<string, string>, recordId: string) {
  fundInfoDeletingRow.value = row
  fundInfoDeletingIndex.value = recordId
  showFundInfoDeleteModal.value = true
}

async function handleFundInfoDelete() {
  fundInfoDeleting.value = true
  try {
    await deleteFundInfoRow(fundInfoActiveSheet.value, fundInfoDeletingIndex.value)
    toast?.success?.('删除成功')
    showFundInfoDeleteModal.value = false
    loadFundInfo()
    loadFundInfoSheets()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail || '删除失败')
  } finally {
    fundInfoDeleting.value = false
  }
}

async function handleFundInfoExport() {
  try {
    await exportFundInfoSheet(fundInfoActiveSheet.value)
    toast?.success?.('导出已开始')
  } catch (e: any) {
    toast?.error?.(e?.message || '导出失败')
  }
}

function handleFundInfoImportClick() {
  fundInfoFileInput.value?.click()
}

async function handleFundInfoImport(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  fundInfoImporting.value = true
  try {
    const result = await importFundInfoRows(fundInfoActiveSheet.value, file)
    toast?.success?.(result.message || `导入 ${result.imported} 条`)
    loadFundInfo()
    loadFundInfoSheets()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail || '导入失败')
  } finally {
    fundInfoImporting.value = false
    input.value = ''
  }
}

// ============ 数据提取模块（读取 docs/rule_engine/表格提取规则表.xlsx） ============
const extSheets = ref<ExtractionRuleSheet[]>([])
const extActiveSheet = ref('')
const extHeaders = ref<string[]>([])
const extRows = ref<Record<string, string>[]>([])
const extTotal = ref(0)
const extPage = ref(1)
const extPageSize = 20
const extLoading = ref(false)
const extError = ref('')
const extSearch = ref('')
const extReportType = ref('')

async function loadExtSheets() {
  try {
    const data = await listExtractionRuleSheets()
    extSheets.value = data.sheets || []
    if (extSheets.value.length > 0 && !extActiveSheet.value) {
      extActiveSheet.value = extSheets.value[0].name
    }
  } catch (e) {
    console.warn('加载表格提取规则 sheet 列表失败', e)
    extSheets.value = []
  }
}

async function loadExtractionRules() {
  extLoading.value = true
  extError.value = ''
  try {
    if (!extActiveSheet.value && extSheets.value.length === 0) {
      await loadExtSheets()
    }
    const data = await listExtractionRules({
      sheet: extActiveSheet.value || undefined,
      page: extPage.value,
      pageSize: extPageSize,
      search: extSearch.value || undefined,
      reportType: extReportType.value || undefined,
    })
    extActiveSheet.value = data.sheet
    extHeaders.value = data.headers || []
    extRows.value = data.items || []
    extTotal.value = data.total || 0
  } catch (e: any) {
    extError.value = e?.response?.data?.detail || '加载表格提取规则失败，请稍后重试'
  } finally {
    extLoading.value = false
  }
}

function handleExtSheetChange() {
  extPage.value = 1
  extSearch.value = ''
  extReportType.value = ''
  loadExtractionRules()
}

function handleExtSheetChip(name: string) {
  // 清空账务激活 sheet，否则 isAcctSheetActive 保持 true，模板仍渲染账务分支，
  // 表现为点击 ext chip「无反应」（账务管线切回 ext 管线的关键）
  acctExtActiveSheet.value = ''
  extActiveSheet.value = name
  handleExtSheetChange()
}

function handleExtSearch() {
  extPage.value = 1
  loadExtractionRules()
}

function handleExtReportTypeChange() {
  extPage.value = 1
  loadExtractionRules()
}

const {
  totalPages: extTotalPages,
  pageNumbers: extPageNumbers,
  goToPage: goToExtPage,
  handleGap: handleExtPageGap,
} = useQuickPagination({
  total: extTotal,
  currentPage: extPage,
  pageSize: extPageSize,
  loading: extLoading,
  onLoad: () => loadExtractionRules(),
})

// 数据提取 CRUD
const showExtEditModal = ref(false)
const extEditMode = ref<'add' | 'edit'>('add')
const extEditingRow = ref<Record<string, string>>({})
const extEditingIndex = ref('')
const extSubmitting = ref(false)

const showExtDeleteModal = ref(false)
const extDeletingIndex = ref('')
const extDeletingRow = ref<Record<string, string> | null>(null)
const extDeleting = ref(false)

const extImporting = ref(false)
const extFileInput = ref<HTMLInputElement | null>(null)

function openExtAddModal() {
  extEditMode.value = 'add'
  extEditingRow.value = {}
  extHeaders.value.forEach(h => {
    if (h === '报告类型' && extReportType.value) {
      extEditingRow.value[h] = extReportType.value
    } else {
      extEditingRow.value[h] = ''
    }
  })
  extEditingIndex.value = ''
  showExtEditModal.value = true
}

function openExtEditModal(row: Record<string, string>, recordId: string) {
  extEditMode.value = 'edit'
  extEditingRow.value = { ...row }
  extEditingIndex.value = recordId
  showExtEditModal.value = true
}

async function handleExtSubmit() {
  extSubmitting.value = true
  try {
    if (extEditMode.value === 'add') {
      await addExtractionRuleRow(extActiveSheet.value, extEditingRow.value)
      toast?.success?.('新增成功')
    } else {
      await updateExtractionRuleRow(extActiveSheet.value, extEditingIndex.value, extEditingRow.value)
      toast?.success?.('更新成功')
    }
    showExtEditModal.value = false
    loadExtractionRules()
    loadExtSheets()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail || '操作失败')
  } finally {
    extSubmitting.value = false
  }
}

function openExtDeleteModal(row: Record<string, string>, recordId: string) {
  extDeletingRow.value = row
  extDeletingIndex.value = recordId
  showExtDeleteModal.value = true
}

async function handleExtDelete() {
  extDeleting.value = true
  try {
    await deleteExtractionRuleRow(extActiveSheet.value, extDeletingIndex.value)
    toast?.success?.('删除成功')
    showExtDeleteModal.value = false
    loadExtractionRules()
    loadExtSheets()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail || '删除失败')
  } finally {
    extDeleting.value = false
  }
}

async function handleExtExport() {
  try {
    await exportExtractionRuleSheet(extActiveSheet.value)
    toast?.success?.('导出已开始')
  } catch (e: any) {
    toast?.error?.(e?.message || '导出失败')
  }
}

function handleExtImportClick() {
  extFileInput.value?.click()
}

async function handleExtImport(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  extImporting.value = true
  try {
    const result = await importExtractionRuleRows(extActiveSheet.value, file)
    toast?.success?.(result.message || `导入 ${result.imported} 条`)
    loadExtractionRules()
    loadExtSheets()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail || '导入失败')
  } finally {
    extImporting.value = false
    input.value = ''
  }
}

// ============ 钩稽公式模块（读取 docs/rule_engine/勾稽规则表.xlsx） ============
// 固定四个子标签页，对应 DB 中四张勾稽规则表
const RECON_FIXED_SHEETS: ReconRuleSheet[] = [
  { name: '当期勾稽', rows: 0 },
  { name: '跨期勾稽', rows: 0 },
  { name: '审计报告勾稽', rows: 0 },
  { name: '账务数据勾稽', rows: 0 },
]
const reconSheets = ref<ReconRuleSheet[]>(RECON_FIXED_SHEETS.map(s => ({ ...s })))
const reconActiveSheet = ref('')
const reconHeaders = ref<string[]>([])
const reconRows = ref<Record<string, string>[]>([])
const reconTotal = ref(0)
const reconPage = ref(1)
const reconPageSize = 20
const reconLoading = ref(false)
const reconError = ref('')
const reconSearch = ref('')

async function loadReconSheets() {
  try {
    const data = await listReconRuleSheets()
    // 用后端返回的 rows 数更新固定标签页，保持四个标签页始终展示
    const serverRows = new Map((data.sheets || []).map(s => [s.name, s.rows]))
    reconSheets.value = RECON_FIXED_SHEETS.map(s => ({
      name: s.name,
      rows: serverRows.get(s.name) ?? 0,
    }))
  } catch (e) {
    console.warn('加载勾稽规则 sheet 列表失败', e)
    // 保留固定标签页（rows=0），不清空
  }
  if (!reconActiveSheet.value && reconSheets.value.length > 0) {
    reconActiveSheet.value = reconSheets.value[0].name
  }
}

async function loadReconRules() {
  reconLoading.value = true
  reconError.value = ''
  try {
    if (!reconActiveSheet.value && reconSheets.value.length === 0) {
      await loadReconSheets()
    }
    const data = await listReconRules({
      sheet: reconActiveSheet.value || undefined,
      page: reconPage.value,
      pageSize: reconPageSize,
      search: reconSearch.value || undefined,
    })
    reconActiveSheet.value = data.sheet
    reconHeaders.value = data.headers || []
    reconRows.value = data.items || []
    reconTotal.value = data.total || 0
  } catch (e: any) {
    reconError.value = e?.response?.data?.detail || '加载勾稽规则失败，请稍后重试'
  } finally {
    reconLoading.value = false
  }
}

function handleReconSheetChange() {
  reconPage.value = 1
  reconSearch.value = ''
  loadReconRules()
}

function handleReconSheetChip(name: string) {
  reconActiveSheet.value = name
  handleReconSheetChange()
}

function handleReconSearch() {
  reconPage.value = 1
  loadReconRules()
}

const {
  totalPages: reconTotalPages,
  pageNumbers: reconPageNumbers,
  goToPage: goToReconPage,
  handleGap: handleReconPageGap,
} = useQuickPagination({
  total: reconTotal,
  currentPage: reconPage,
  pageSize: reconPageSize,
  loading: reconLoading,
  onLoad: () => loadReconRules(),
})

// 钩稽公式 CRUD
const showReconEditModal = ref(false)
const reconEditMode = ref<'add' | 'edit'>('add')
const reconEditingRow = ref<Record<string, string>>({})
const reconEditingIndex = ref('')
const reconSubmitting = ref(false)

const showReconDeleteModal = ref(false)
const reconDeletingIndex = ref('')
const reconDeletingRow = ref<Record<string, string> | null>(null)
const reconDeleting = ref(false)

const reconImporting = ref(false)
const reconFileInput = ref<HTMLInputElement | null>(null)

function openReconAddModal() {
  reconEditMode.value = 'add'
  reconEditingRow.value = {}
  reconHeaders.value.forEach(h => { reconEditingRow.value[h] = '' })
  reconEditingIndex.value = ''
  showReconEditModal.value = true
}

function openReconEditModal(row: Record<string, string>, recordId: string) {
  reconEditMode.value = 'edit'
  reconEditingRow.value = { ...row }
  reconEditingIndex.value = recordId
  showReconEditModal.value = true
}

async function handleReconSubmit() {
  reconSubmitting.value = true
  try {
    if (reconEditMode.value === 'add') {
      await addReconRuleRow(reconActiveSheet.value, reconEditingRow.value)
      toast?.success?.('新增成功')
    } else {
      await updateReconRuleRow(reconActiveSheet.value, reconEditingIndex.value, reconEditingRow.value)
      toast?.success?.('更新成功')
    }
    showReconEditModal.value = false
    loadReconRules()
    loadReconSheets()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail || '操作失败')
  } finally {
    reconSubmitting.value = false
  }
}

function openReconDeleteModal(row: Record<string, string>, recordId: string) {
  reconDeletingRow.value = row
  reconDeletingIndex.value = recordId
  showReconDeleteModal.value = true
}

async function handleReconDelete() {
  reconDeleting.value = true
  try {
    await deleteReconRuleRow(reconActiveSheet.value, reconDeletingIndex.value)
    toast?.success?.('删除成功')
    showReconDeleteModal.value = false
    loadReconRules()
    loadReconSheets()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail || '删除失败')
  } finally {
    reconDeleting.value = false
  }
}

async function handleReconExport() {
  try {
    await exportReconRuleSheet(reconActiveSheet.value)
    toast?.success?.('导出已开始')
  } catch (e: any) {
    toast?.error?.(e?.message || '导出失败')
  }
}

function handleReconImportClick() {
  reconFileInput.value?.click()
}

async function handleReconImport(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  reconImporting.value = true
  try {
    const result = await importReconRuleRows(reconActiveSheet.value, file)
    toast?.success?.(result.message || `导入 ${result.imported} 条`)
    loadReconRules()
    loadReconSheets()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail || '导入失败')
  } finally {
    reconImporting.value = false
    input.value = ''
  }
}

// ============ 账务数据提取模块（读取 docs/rule_engine/账务数据提取规则表.xlsx） ============
const acctExtSheets = ref<AccountRuleSheet[]>([])
const acctExtActiveSheet = ref('')
const acctExtHeaders = ref<string[]>([])
const acctExtRows = ref<Record<string, string>[]>([])
const acctExtTotal = ref(0)
const acctExtPage = ref(1)
const acctExtPageSize = 20
const acctExtLoading = ref(false)
const acctExtError = ref('')
const acctExtSearch = ref('')

async function loadAcctExtSheets() {
  try {
    const data = await listAccountRuleSheets()
    acctExtSheets.value = data.sheets || []
    // 不在此自动选中第一个账务 sheet：acctExtActiveSheet 为空表示 ext 管线激活，
    // 自动选中会让 isAcctSheetActive 恒为 true，导致 ext chip 点击无法切换视图
  } catch (e) {
    console.warn('加载账务数据提取规则 sheet 列表失败', e)
    acctExtSheets.value = []
    // 非阻塞降级：仅账务 chip 缺席，数据提取其余 chip 不受影响
    toast?.warning?.('账务提取规则加载失败，数据提取其余功能不受影响')
  }
}

async function loadAcctExtRules() {
  acctExtLoading.value = true
  acctExtError.value = ''
  try {
    if (!acctExtActiveSheet.value && acctExtSheets.value.length === 0) {
      await loadAcctExtSheets()
    }
    const data = await listAccountRules({
      sheet: acctExtActiveSheet.value || undefined,
      page: acctExtPage.value,
      pageSize: acctExtPageSize,
      search: acctExtSearch.value || undefined,
    })
    acctExtActiveSheet.value = data.sheet
    acctExtHeaders.value = data.headers || []
    acctExtRows.value = data.items || []
    acctExtTotal.value = data.total || 0
  } catch (e: any) {
    acctExtError.value = e?.response?.data?.detail || '加载账务数据提取规则失败，请稍后重试'
  } finally {
    acctExtLoading.value = false
  }
}

function handleAcctExtSheetChange() {
  acctExtPage.value = 1
  acctExtSearch.value = ''
  loadAcctExtRules()
}

function handleAcctExtSheetChip(name: string) {
  acctExtActiveSheet.value = name
  handleAcctExtSheetChange()
}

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

function handleAcctExtSearch() {
  acctExtPage.value = 1
  loadAcctExtRules()
}

const {
  totalPages: acctExtTotalPages,
  pageNumbers: acctExtPageNumbers,
  goToPage: goToAcctExtPage,
  handleGap: handleAcctExtPageGap,
} = useQuickPagination({
  total: acctExtTotal,
  currentPage: acctExtPage,
  pageSize: acctExtPageSize,
  loading: acctExtLoading,
  onLoad: () => loadAcctExtRules(),
})

// 账务数据提取 CRUD
const showAcctExtEditModal = ref(false)
const acctExtEditMode = ref<'add' | 'edit'>('add')
const acctExtEditingRow = ref<Record<string, string>>({})
const acctExtEditingIndex = ref('')
const acctExtSubmitting = ref(false)

const showAcctExtDeleteModal = ref(false)
const acctExtDeletingIndex = ref('')
const acctExtDeletingRow = ref<Record<string, string> | null>(null)
const acctExtDeleting = ref(false)

const acctExtImporting = ref(false)
const acctExtFileInput = ref<HTMLInputElement | null>(null)

function openAcctExtAddModal() {
  acctExtEditMode.value = 'add'
  acctExtEditingRow.value = {}
  acctExtHeaders.value.forEach(h => { acctExtEditingRow.value[h] = '' })
  acctExtEditingIndex.value = ''
  showAcctExtEditModal.value = true
}

function openAcctExtEditModal(row: Record<string, string>, recordId: string) {
  acctExtEditMode.value = 'edit'
  acctExtEditingRow.value = { ...row }
  acctExtEditingIndex.value = recordId
  showAcctExtEditModal.value = true
}

async function handleAcctExtSubmit() {
  acctExtSubmitting.value = true
  try {
    if (acctExtEditMode.value === 'add') {
      await addAccountRuleRow(acctExtActiveSheet.value, acctExtEditingRow.value)
      toast?.success?.('新增成功')
    } else {
      await updateAccountRuleRow(acctExtActiveSheet.value, acctExtEditingIndex.value, acctExtEditingRow.value)
      toast?.success?.('更新成功')
    }
    showAcctExtEditModal.value = false
    loadAcctExtRules()
    loadAcctExtSheets()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail || '操作失败')
  } finally {
    acctExtSubmitting.value = false
  }
}

function openAcctExtDeleteModal(row: Record<string, string>, recordId: string) {
  acctExtDeletingRow.value = row
  acctExtDeletingIndex.value = recordId
  showAcctExtDeleteModal.value = true
}

async function handleAcctExtDelete() {
  acctExtDeleting.value = true
  try {
    await deleteAccountRuleRow(acctExtActiveSheet.value, acctExtDeletingIndex.value)
    toast?.success?.('删除成功')
    showAcctExtDeleteModal.value = false
    loadAcctExtRules()
    loadAcctExtSheets()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail || '删除失败')
  } finally {
    acctExtDeleting.value = false
  }
}

async function handleAcctExtExport() {
  try {
    await exportAccountRuleSheet(acctExtActiveSheet.value)
    toast?.success?.('导出已开始')
  } catch (e: any) {
    toast?.error?.(e?.message || '导出失败')
  }
}

function handleAcctExtImportClick() {
  acctExtFileInput.value?.click()
}

async function handleAcctExtImport(event: Event) {
  const input = event.target as HTMLInputElement
  const file = input.files?.[0]
  if (!file) return
  acctExtImporting.value = true
  try {
    const result = await importAccountRuleRows(acctExtActiveSheet.value, file)
    toast?.success?.(result.message || `导入 ${result.imported} 条`)
    loadAcctExtRules()
    loadAcctExtSheets()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail || '导入失败')
  } finally {
    acctExtImporting.value = false
    input.value = ''
  }
}

// ============ 页面视图状态同步 (View State) ============
// 列可见性定义
const classificationColumnVisibility = ref<Record<string, boolean>>({
  ruleCode: true,
  ruleName: true,
  severity: true,
  enabled: true
})
const fundInfoColumnVisibility = ref<Record<string, boolean>>({
  fundCode: true,
  fundName: true,
  reportType: true
})
const extColumnVisibility = ref<Record<string, boolean>>({
  extractCode: true,
  sheetName: true,
  fieldName: true
})
const reconColumnVisibility = ref<Record<string, boolean>>({
  ruleNo: true,
  formula: true,
  severity: true
})
const acctExtColumnVisibility = ref<Record<string, boolean>>({
  ruleNo: true,
  fieldName: true,
  formula: true
})

const saveGlobalState = bindStateToConfig('_global', { activeTab }, {
  immediateKeys: ['activeTab']
})
const saveClassificationState = bindStateToConfig('classification', {
  activeSubCategory,
  filters,
  page: currentPage,
  pageSize,
  selectAll,
  columnVisibility: classificationColumnVisibility
}, {
  immediateKeys: ['activeSubCategory', 'page', 'pageSize', 'selectAll']
})
const saveFundInfoState = bindStateToConfig('fundInfo', {
  activeSheet: fundInfoActiveSheet,
  page: fundInfoPage,
  search: fundInfoSearch,
  reportType: fundInfoReportType,
  columnVisibility: fundInfoColumnVisibility
}, {
  immediateKeys: ['activeSheet', 'page']
})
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
const saveReconState = bindStateToConfig('reconciliation', {
  activeSheet: reconActiveSheet,
  page: reconPage,
  search: reconSearch,
  columnVisibility: reconColumnVisibility
}, {
  immediateKeys: ['activeSheet', 'page']
})
onMounted(async () => {
  await loadPageModules(FALLBACK_TAB_META as any)
  tabMeta.value = withFormulaEditorTab(tabMeta.value)
  if (!tabMeta.value[activeTab.value]) {
    activeTab.value = Object.keys(tabMeta.value)[0] || 'classification'
  }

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

  // 水合恢复后再次校验：历史 _global 状态可能残留已迁出的 textAudit
  if (!tabMeta.value[activeTab.value]) {
    activeTab.value = Object.keys(tabMeta.value)[0] || 'classification'
  }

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

watch(activeTab, () => {
  if (isHydrating.value) return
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
      category: tabMeta.value[activeTab.value]?.ruleKind,
    })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${tabMeta.value[activeTab.value]?.label || '导出'}_规则导出_${new Date().toISOString().slice(0, 10)}.xlsx`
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
</script>

<template>
  <div class="rules-page">
    <!-- 顶部 Tab 栏（参照知识库管理页布局）：报告分类 | 数据提取 | 钩稽公式 并列 -->
    <div class="tab-bar" style="margin-bottom: 20px;">
      <span
        v-for="(meta, key) in tabMeta"
        :key="key"
        class="tab-item"
        :class="{ active: activeTab === key }"
        @click="activeTab = key as TabKey"
      >{{ meta.icon }} {{ meta.label }}</span>
    </div>

    <!-- ============ 规则列表（仅报告分类） ============ -->
    <div v-if="activeTab === 'classification'" class="card">
      <!-- 二级分类筛选条 + 操作按钮 -->
      <div class="card-header rules-header">
        <span class="card-title">{{ tabMeta[activeTab]?.label }}规则列表 ({{ total }})</span>
        <div class="rules-toolbar">
          <div class="rules-toolbar-left">
            <span
              class="sub-cat-chip"
              :class="{ active: activeSubCategory === '' }"
              @click="activeSubCategory = ''; currentPage = 1; loadRules()"
            >全部</span>
            <span
              v-for="sub in currentSubCategories()"
              :key="sub.code"
              class="sub-cat-chip"
              :class="{ active: activeSubCategory === sub.code }"
              @click="selectSubCategory(sub.code)"
            >{{ sub.name }}</span>
          </div>
          <div class="rules-toolbar-right">
            <button class="btn btn-sm" :disabled="importing" @click="triggerImport">{{ importing ? '导入中...' : '📥 导入' }}</button>
            <input ref="importFileRef" type="file" accept=".xlsx,.json,.csv" style="display: none;" @change="handleImportFile" />
            <button class="btn btn-sm" :disabled="exporting" @click="handleExportRules">{{ exporting ? '导出中...' : '📤 导出' }}</button>
            <button class="btn btn-sm btn-primary" @click="showNewRuleModal = true">＋ 新增</button>
          </div>
        </div>
      </div>

      <!-- 搜索筛选栏 -->
      <div class="filter-bar">
        <input v-model="filters.search" type="text" placeholder="搜索规则名称/编号..." />
        <select v-model="filters.status">
          <option value="">全部状态</option>
          <option>启用</option><option>禁用</option>
        </select>
      </div>

      <!-- 加载态 -->
      <div v-if="loading" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div class="rules-spinner"></div>
        <div style="margin-top: 12px;">加载中...</div>
      </div>

      <!-- 空数据态 -->
      <div v-else-if="rules.length === 0" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div style="font-size: 32px; margin-bottom: 8px;">📭</div>
        <div>暂无{{ tabMeta[activeTab]?.label }}规则，点击「新增」创建</div>
      </div>

      <!-- 规则列表表格 -->
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th style="width: 30px;"><input type="checkbox" v-model="selectAll" @change="toggleSelectAll" /></th>
              <th style="width: 110px;">规则编号</th>
              <th>规则名称</th>
              <th style="width: 80px;">严重度</th>
              <th style="width: 70px;">版本</th>
              <th style="width: 70px;">状态</th>
              <th style="width: 220px;">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="rule in rules" :key="rule.id" :class="{ 'row-selected': rule.selected }">
              <td><input type="checkbox" v-model="rule.selected" /></td>
              <td><span class="tag tag-primary">{{ rule.code }}</span></td>
              <td><span class="rule-name-cell" :title="rule.name">{{ rule.name }}</span></td>
              <td>
                <span class="tag" :class="'tag-' + rule.severity">{{ rule.severity === 'danger' ? '严重' : rule.severity === 'warning' ? '警告' : '提示' }}</span>
              </td>
              <td><span class="version-tag">{{ rule.version }}</span></td>
              <td>
                <span :class="rule.enabled ? 'tag tag-success' : 'tag tag-skip'">
                  {{ rule.enabled ? '启用' : '禁用' }}
                </span>
              </td>
              <td>
                <div class="action-btns">
                  <button class="btn btn-sm" @click="openEditModal(rule)">编辑</button>
                  <button class="btn btn-sm" @click="openTestModal(rule)">测试</button>
                  <button class="btn btn-sm" @click="openVersionModal(rule)">版本</button>
                  <button class="btn btn-sm" @click="handleToggleRule(rule.id, rule.enabled)">{{ rule.enabled ? '禁用' : '启用' }}</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- ============ 基金信息模块（读取 docs/rule_engine/基金信息表.xlsx） ============ -->
    <div v-if="activeTab === 'fundInfo'" class="card">
      <div class="card-header rules-header">
        <span class="card-title">基金信息表 ({{ fundInfoTotal }} 条)</span>
        <div class="rules-toolbar">
          <div class="rules-toolbar-left">
            <span
              v-for="s in fundInfoSheets"
              :key="s.name"
              class="sub-cat-chip"
              :class="{ active: fundInfoActiveSheet === s.name }"
              @click="handleFundInfoSheetChip(s.name)"
            >{{ s.name }} ({{ s.rows }})</span>
          </div>
          <div class="rules-toolbar-right">
            <button class="btn btn-sm" :disabled="fundInfoImporting" @click="handleFundInfoImportClick">{{ fundInfoImporting ? '导入中...' : '📥 导入' }}</button>
            <input ref="fundInfoFileInput" type="file" accept=".xlsx,.xls" style="display: none;" @change="handleFundInfoImport" />
            <button class="btn btn-sm" :disabled="fundInfoLoading" @click="handleFundInfoExport">📤 导出</button>
            <button class="btn btn-sm btn-primary" @click="openFundInfoAddModal">＋ 新增</button>
          </div>
        </div>
      </div>

      <!-- 搜索筛选栏 -->
      <div class="filter-bar">
        <select
          v-if="fundInfoActiveSheet === '基金表格信息'"
          v-model="fundInfoReportType"
          class="form-select"
          style="width: auto; min-width: 120px;"
          @change="handleFundInfoReportTypeChange"
        >
          <option value="">全部报告类型</option>
          <option value="年报">年报</option>
          <option value="中报">中报</option>
          <option value="季报">季报</option>
        </select>
        <input v-model="fundInfoSearch" type="text" placeholder="搜索基金代码或名称..." @keydown.enter="handleFundInfoSearch" />
        <button class="btn btn-sm" @click="handleFundInfoSearch">🔍 搜索</button>
      </div>

      <!-- 加载态 -->
      <div v-if="fundInfoLoading" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div class="rules-spinner"></div>
        <div style="margin-top: 12px;">加载中...</div>
      </div>

      <!-- 错误态 -->
      <div v-else-if="fundInfoError" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div style="font-size: 32px; margin-bottom: 8px;">⚠️</div>
        <div style="margin-bottom: 12px;">{{ fundInfoError }}</div>
        <button class="btn btn-sm btn-primary" @click="loadFundInfo">重新加载</button>
      </div>

      <!-- 空数据态 -->
      <div v-else-if="fundInfoRows.length === 0" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div style="font-size: 32px; margin-bottom: 8px;">📭</div>
        <div>{{ fundInfoSearch ? '未找到匹配的记录' : '该 sheet 暂无数据，点击「新增」添加' }}</div>
      </div>

      <!-- 数据表格 -->
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th style="width: 50px;">序号</th>
              <th v-for="h in fundInfoHeaders" :key="h">{{ h }}</th>
              <th style="width: 120px;">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, idx) in fundInfoRows" :key="idx">
              <td><span class="mono">{{ (fundInfoPage - 1) * fundInfoPageSize + idx + 1 }}</span></td>
              <td v-for="h in fundInfoHeaders" :key="h">
                <span :class="{ 'mono': h.includes('代码') }" :title="row[h]">{{ row[h] || '—' }}</span>
              </td>
              <td>
                <div class="action-btns">
                  <button class="btn btn-sm" @click="openFundInfoEditModal(row, row.id)">编辑</button>
                  <button class="btn btn-sm btn-danger-text" @click="openFundInfoDeleteModal(row, row.id)">删除</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 分页 -->
      <div v-if="!fundInfoLoading && !fundInfoError && fundInfoTotalPages > 1" class="pagination fund-info-pagination">
        <div class="pagination-info">共 {{ fundInfoTotal }} 条 / {{ fundInfoTotalPages }} 页，每页 {{ fundInfoPageSize }} 条</div>
        <div class="pagination-controls">
          <button class="btn btn-sm" :disabled="fundInfoPage <= 1 || fundInfoLoading" @click="goToFundInfoPage(fundInfoPage - 1)">上一页</button>
          <template v-for="(p, idx) in fundInfoPageNumbers" :key="idx">
            <span
              v-if="p === 'prev-gap' || p === 'next-gap'"
              class="pagination-ellipsis pagination-ellipsis-clickable"
              :title="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
              tabindex="0"
              role="button"
              :aria-label="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
              @click="handleFundInfoPageGap(p as 'prev-gap' | 'next-gap')"
              @keydown.enter="handleFundInfoPageGap(p as 'prev-gap' | 'next-gap')"
            >…</span>
            <button
              v-else
              class="btn btn-sm pagination-page-btn"
              :class="{ 'pagination-page-active': p === fundInfoPage }"
              :disabled="fundInfoLoading"
              @click="goToFundInfoPage(p as number)"
            >{{ p }}</button>
          </template>
          <button class="btn btn-sm" :disabled="fundInfoPage >= fundInfoTotalPages || fundInfoLoading" @click="goToFundInfoPage(fundInfoPage + 1)">下一页</button>
        </div>
      </div>
    </div>

    <!-- 基金信息 编辑/新增弹窗 -->
    <div v-if="showFundInfoEditModal" class="modal-overlay active" @click.self="showFundInfoEditModal = false">
      <div class="modal" style="width: 600px;">
        <div class="modal-header">{{ fundInfoEditMode === 'add' ? '＋ 新增记录' : '✏️ 编辑记录' }} — {{ fundInfoActiveSheet }}</div>
        <div class="modal-body">
          <div v-for="h in fundInfoHeaders" :key="h" class="form-row">
            <label class="form-label">{{ h }}</label>
            <select
              v-if="h === '报告类型'"
              v-model="fundInfoEditingRow[h]"
              class="form-select"
            >
              <option value="">请选择报告类型</option>
              <option value="年报">年报</option>
              <option value="中报">中报</option>
              <option value="季报">季报</option>
            </select>
            <textarea v-else v-model="fundInfoEditingRow[h]" class="form-textarea" rows="1" style="min-height: 32px; resize: none;"></textarea>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showFundInfoEditModal = false">取消</button>
          <button class="btn btn-primary" :disabled="fundInfoSubmitting" @click="handleFundInfoSubmit">{{ fundInfoSubmitting ? '提交中...' : '确认' }}</button>
        </div>
      </div>
    </div>

    <!-- 基金信息 删除确认弹窗 -->
    <div v-if="showFundInfoDeleteModal" class="modal-overlay active" @click.self="showFundInfoDeleteModal = false">
      <div class="modal" style="width: 400px;">
        <div class="modal-header">⚠️ 确认删除</div>
        <div class="modal-body">
          <div style="text-align: center; padding: 12px 0;">
            <div style="font-size: 14px; margin-bottom: 8px;">确定要删除该行记录吗？</div>
            <div v-if="fundInfoDeletingRow" style="font-size: 12px; color: var(--text-sub); max-height: 100px; overflow-y: auto; text-align: left; background: #F8FAFC; padding: 8px; border-radius: 6px;">
              <div v-for="h in fundInfoHeaders" :key="h" style="margin-bottom: 2px;">
                <strong>{{ h }}:</strong> {{ fundInfoDeletingRow[h] || '—' }}
              </div>
            </div>
            <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">此操作不可恢复</div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showFundInfoDeleteModal = false">取消</button>
          <button class="btn btn-danger" :disabled="fundInfoDeleting" @click="handleFundInfoDelete">{{ fundInfoDeleting ? '删除中...' : '确认删除' }}</button>
        </div>
      </div>
    </div>

    <!-- ============ 数据提取模块（读取 docs/rule_engine/表格提取规则表.xlsx） ============ -->
    <div v-if="activeTab === 'extraction'" class="card">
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

      <template v-if="!isAcctSheetActive">
        <!-- 加载态 -->
        <div v-if="extLoading" style="text-align: center; padding: 40px; color: var(--text-sub);">
          <div class="rules-spinner"></div>
          <div style="margin-top: 12px;">加载中...</div>
        </div>

        <!-- 错误态 -->
        <div v-else-if="extError" style="text-align: center; padding: 40px; color: var(--text-sub);">
          <div style="font-size: 32px; margin-bottom: 8px;">⚠️</div>
          <div style="margin-bottom: 12px;">{{ extError }}</div>
          <button class="btn btn-sm btn-primary" @click="loadExtractionRules">重新加载</button>
        </div>

        <!-- 空数据态 -->
        <div v-else-if="extRows.length === 0" style="text-align: center; padding: 40px; color: var(--text-sub);">
          <div style="font-size: 32px; margin-bottom: 8px;">📭</div>
          <div>{{ extSearch ? '未找到匹配的记录' : '该 sheet 暂无数据，点击「新增」添加' }}</div>
        </div>

        <!-- 数据表格 -->
        <div v-else class="table-container ext-table-container">
          <table class="ext-table">
            <thead>
              <tr>
                <th style="width: 50px;">序号</th>
                <th v-for="h in extHeaders" :key="h" :class="{ 'ext-col-name': h === '表格名称' }">{{ h }}</th>
                <th style="width: 120px;">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, idx) in extRows" :key="idx">
                <td><span class="mono">{{ (extPage - 1) * extPageSize + idx + 1 }}</span></td>
                <td v-for="h in extHeaders" :key="h" :class="{ 'ext-cell-name': h === '表格名称' }">
                  <span v-if="h.startsWith('表格名称')" class="ext-name-cell" :title="row[h]">{{ row[h] || '—' }}</span>
                  <span v-else-if="h.includes('关键词')" class="ext-keyword-cell" :title="row[h]">{{ row[h] || '—' }}</span>
                  <span v-else-if="row[h]" class="mono">{{ row[h] }}</span>
                  <span v-else style="color: var(--text-sub);">—</span>
                </td>
                <td>
                  <div class="action-btns">
                    <button class="btn btn-sm" @click="openExtEditModal(row, row.id)">编辑</button>
                    <button class="btn btn-sm btn-danger-text" @click="openExtDeleteModal(row, row.id)">删除</button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- 分页 -->
        <div v-if="!extLoading && !extError && extTotalPages > 1" class="pagination fund-info-pagination">
          <div class="pagination-info">共 {{ extTotal }} 条 / {{ extTotalPages }} 页，每页 {{ extPageSize }} 条</div>
          <div class="pagination-controls">
            <button class="btn btn-sm" :disabled="extPage <= 1 || extLoading" @click="goToExtPage(extPage - 1)">上一页</button>
            <template v-for="(p, idx) in extPageNumbers" :key="idx">
              <span
                v-if="p === 'prev-gap' || p === 'next-gap'"
                class="pagination-ellipsis pagination-ellipsis-clickable"
                :title="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
                tabindex="0"
                role="button"
                :aria-label="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
                @click="handleExtPageGap(p as 'prev-gap' | 'next-gap')"
                @keydown.enter="handleExtPageGap(p as 'prev-gap' | 'next-gap')"
              >…</span>
              <button
                v-else
                class="btn btn-sm pagination-page-btn"
                :class="{ 'pagination-page-active': p === extPage }"
                :disabled="extLoading"
                @click="goToExtPage(p as number)"
              >{{ p }}</button>
            </template>
            <button class="btn btn-sm" :disabled="extPage >= extTotalPages || extLoading" @click="goToExtPage(extPage + 1)">下一页</button>
          </div>
        </div>
      </template>

      <template v-else>
        <!-- 加载态 -->
        <div v-if="acctExtLoading" style="text-align: center; padding: 40px; color: var(--text-sub);">
          <div class="rules-spinner"></div>
          <div style="margin-top: 12px;">加载中...</div>
        </div>

        <!-- 错误态 -->
        <div v-else-if="acctExtError" style="text-align: center; padding: 40px; color: var(--text-sub);">
          <div style="font-size: 32px; margin-bottom: 8px;">⚠️</div>
          <div style="margin-bottom: 12px;">{{ acctExtError }}</div>
          <button class="btn btn-sm btn-primary" @click="loadAcctExtRules">重新加载</button>
        </div>

        <!-- 空数据态 -->
        <div v-else-if="acctExtRows.length === 0" style="text-align: center; padding: 40px; color: var(--text-sub);">
          <div style="font-size: 32px; margin-bottom: 8px;">📭</div>
          <div>{{ acctExtSearch ? '未找到匹配的记录' : '该 sheet 暂无数据，点击「新增」添加' }}</div>
        </div>

        <!-- 数据表格 -->
        <div v-else class="table-container ext-table-container">
          <table class="ext-table">
            <thead>
              <tr>
                <th style="width: 50px;">序号</th>
                <th v-for="h in acctExtHeaders" :key="h">{{ h }}</th>
                <th style="width: 120px;">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="(row, idx) in acctExtRows" :key="idx">
                <td><span class="mono">{{ (acctExtPage - 1) * acctExtPageSize + idx + 1 }}</span></td>
                <td v-for="h in acctExtHeaders" :key="h">
                  <span v-if="row[h]" class="mono">{{ row[h] }}</span>
                  <span v-else style="color: var(--text-sub);">—</span>
                </td>
                <td>
                  <div class="action-btns">
                    <button class="btn btn-sm" @click="openAcctExtEditModal(row, row.id)">编辑</button>
                    <button class="btn btn-sm btn-danger-text" @click="openAcctExtDeleteModal(row, row.id)">删除</button>
                  </div>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- 分页 -->
        <div v-if="!acctExtLoading && !acctExtError && acctExtTotalPages > 1" class="pagination fund-info-pagination">
          <div class="pagination-info">共 {{ acctExtTotal }} 条 / {{ acctExtTotalPages }} 页，每页 {{ acctExtPageSize }} 条</div>
          <div class="pagination-controls">
            <button class="btn btn-sm" :disabled="acctExtPage <= 1 || acctExtLoading" @click="goToAcctExtPage(acctExtPage - 1)">上一页</button>
            <template v-for="(p, idx) in acctExtPageNumbers" :key="idx">
              <span
                v-if="p === 'prev-gap' || p === 'next-gap'"
                class="pagination-ellipsis pagination-ellipsis-clickable"
                :title="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
                tabindex="0"
                role="button"
                :aria-label="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
                @click="handleAcctExtPageGap(p as 'prev-gap' | 'next-gap')"
                @keydown.enter="handleAcctExtPageGap(p as 'prev-gap' | 'next-gap')"
              >…</span>
              <button
                v-else
                class="btn btn-sm pagination-page-btn"
                :class="{ 'pagination-page-active': p === acctExtPage }"
                :disabled="acctExtLoading"
                @click="goToAcctExtPage(p as number)"
              >{{ p }}</button>
            </template>
            <button class="btn btn-sm" :disabled="acctExtPage >= acctExtTotalPages || acctExtLoading" @click="goToAcctExtPage(acctExtPage + 1)">下一页</button>
          </div>
        </div>
      </template>
    </div>

    <!-- 数据提取 编辑/新增弹窗 -->
    <div v-if="showExtEditModal" class="modal-overlay active" @click.self="showExtEditModal = false">
      <div class="modal" style="width: 700px;">
        <div class="modal-header">{{ extEditMode === 'add' ? '＋ 新增记录' : '✏️ 编辑记录' }} — {{ extActiveSheet }}</div>
        <div class="modal-body" style="max-height: 60vh; overflow-y: auto;">
          <div v-for="h in extHeaders" :key="h" class="form-row">
            <label class="form-label">{{ h }}</label>
            <select
              v-if="h === '报告类型'"
              v-model="extEditingRow[h]"
              class="form-select"
            >
              <option value="">请选择报告类型</option>
              <option value="年报">年报</option>
              <option value="中报">中报</option>
              <option value="季报">季报</option>
              <option value="审计报告">审计报告</option>
            </select>
            <textarea v-else v-model="extEditingRow[h]" class="form-textarea" rows="1" style="min-height: 32px; resize: vertical;"></textarea>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showExtEditModal = false">取消</button>
          <button class="btn btn-primary" :disabled="extSubmitting" @click="handleExtSubmit">{{ extSubmitting ? '提交中...' : '确认' }}</button>
        </div>
      </div>
    </div>

    <!-- 数据提取 删除确认弹窗 -->
    <div v-if="showExtDeleteModal" class="modal-overlay active" @click.self="showExtDeleteModal = false">
      <div class="modal" style="width: 400px;">
        <div class="modal-header">⚠️ 确认删除</div>
        <div class="modal-body">
          <div style="text-align: center; padding: 12px 0;">
            <div style="font-size: 14px; margin-bottom: 8px;">确定要删除该行记录吗？</div>
            <div v-if="extDeletingRow" style="font-size: 12px; color: var(--text-sub); max-height: 120px; overflow-y: auto; text-align: left; background: #F8FAFC; padding: 8px; border-radius: 6px;">
              <div v-for="h in extHeaders" :key="h" style="margin-bottom: 2px;">
                <strong>{{ h }}:</strong> {{ extDeletingRow[h] || '—' }}
              </div>
            </div>
            <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">此操作不可恢复</div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showExtDeleteModal = false">取消</button>
          <button class="btn btn-danger" :disabled="extDeleting" @click="handleExtDelete">{{ extDeleting ? '删除中...' : '确认删除' }}</button>
        </div>
      </div>
    </div>

    <!-- ============ 钩稽公式模块（读取 docs/rule_engine/勾稽规则表.xlsx） ============ -->
    <div v-if="activeTab === 'reconciliation'" class="card">
      <div class="card-header rules-header">
        <span class="card-title">勾稽规则表 ({{ reconTotal }} 条)</span>
        <div class="rules-toolbar">
          <div class="rules-toolbar-left">
            <span
              v-for="s in reconSheets"
              :key="s.name"
              class="sub-cat-chip"
              :class="{ active: reconActiveSheet === s.name }"
              @click="handleReconSheetChip(s.name)"
            >{{ s.name }} ({{ s.rows }})</span>
          </div>
          <div class="rules-toolbar-right">
            <button class="btn btn-sm" :disabled="reconImporting" @click="handleReconImportClick">{{ reconImporting ? '导入中...' : '📥 导入' }}</button>
            <input ref="reconFileInput" type="file" accept=".xlsx,.xls" style="display: none;" @change="handleReconImport" />
            <button class="btn btn-sm" :disabled="reconLoading" @click="handleReconExport">📤 导出</button>
            <button class="btn btn-sm btn-primary" @click="openReconAddModal">＋ 新增</button>
          </div>
        </div>
      </div>

      <!-- 搜索筛选栏 -->
      <div class="filter-bar">
        <input v-model="reconSearch" type="text" placeholder="搜索勾稽公式或基金类型..." @keydown.enter="handleReconSearch" />
        <button class="btn btn-sm" @click="handleReconSearch">🔍 搜索</button>
      </div>

      <!-- 加载态 -->
      <div v-if="reconLoading" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div class="rules-spinner"></div>
        <div style="margin-top: 12px;">加载中...</div>
      </div>

      <!-- 错误态 -->
      <div v-else-if="reconError" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div style="font-size: 32px; margin-bottom: 8px;">⚠️</div>
        <div style="margin-bottom: 12px;">{{ reconError }}</div>
        <button class="btn btn-sm btn-primary" @click="loadReconRules">重新加载</button>
      </div>

      <!-- 空数据态 -->
      <div v-else-if="reconRows.length === 0" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div style="font-size: 32px; margin-bottom: 8px;">📭</div>
        <div>{{ reconSearch ? '未找到匹配的记录' : '该 sheet 暂无数据，点击「新增」添加' }}</div>
      </div>

      <!-- 数据表格 -->
      <div v-else class="table-container ext-table-container">
        <table class="ext-table">
          <thead>
            <tr>
              <th v-for="h in reconHeaders" :key="h" :class="{ 'ext-col-name': h === '勾稽公式' }" :style="h === '序号' ? 'width: 50px;' : ''">{{ h }}</th>
              <th style="width: 120px;">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="(row, idx) in reconRows" :key="idx">
              <td v-for="h in reconHeaders" :key="h" :class="{ 'ext-cell-name': h === '勾稽公式' }">
                <span v-if="h === '勾稽公式'" class="ext-name-cell" :title="row[h]">{{ row[h] || '—' }}</span>
                <span v-else-if="h.includes('类型') || h.includes('代码')" class="ext-keyword-cell" :title="row[h]">{{ row[h] || '—' }}</span>
                <span v-else-if="row[h]" class="mono">{{ row[h] }}</span>
                <span v-else style="color: var(--text-sub);">—</span>
              </td>
              <td>
                <div class="action-btns">
                  <button class="btn btn-sm" @click="openReconEditModal(row, row.id)">编辑</button>
                  <button class="btn btn-sm btn-danger-text" @click="openReconDeleteModal(row, row.id)">删除</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 分页 -->
      <div v-if="!reconLoading && !reconError && reconTotalPages > 1" class="pagination fund-info-pagination">
        <div class="pagination-info">共 {{ reconTotal }} 条 / {{ reconTotalPages }} 页，每页 {{ reconPageSize }} 条</div>
        <div class="pagination-controls">
          <button class="btn btn-sm" :disabled="reconPage <= 1 || reconLoading" @click="goToReconPage(reconPage - 1)">上一页</button>
          <template v-for="(p, idx) in reconPageNumbers" :key="idx">
            <span
              v-if="p === 'prev-gap' || p === 'next-gap'"
              class="pagination-ellipsis pagination-ellipsis-clickable"
              :title="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
              tabindex="0"
              role="button"
              :aria-label="p === 'prev-gap' ? '向前跳转' : '向后跳转'"
              @click="handleReconPageGap(p as 'prev-gap' | 'next-gap')"
              @keydown.enter="handleReconPageGap(p as 'prev-gap' | 'next-gap')"
            >…</span>
            <button
              v-else
              class="btn btn-sm pagination-page-btn"
              :class="{ 'pagination-page-active': p === reconPage }"
              :disabled="reconLoading"
              @click="goToReconPage(p as number)"
            >{{ p }}</button>
          </template>
          <button class="btn btn-sm" :disabled="reconPage >= reconTotalPages || reconLoading" @click="goToReconPage(reconPage + 1)">下一页</button>
        </div>
      </div>
    </div>

    <!-- 钩稽公式 编辑/新增弹窗 -->
    <div v-if="showReconEditModal" class="modal-overlay active" @click.self="showReconEditModal = false">
      <div class="modal" style="width: 700px;">
        <div class="modal-header">{{ reconEditMode === 'add' ? '＋ 新增记录' : '✏️ 编辑记录' }} — {{ reconActiveSheet }}</div>
        <div class="modal-body" style="max-height: 60vh; overflow-y: auto;">
          <div v-for="h in reconHeaders" :key="h" class="form-row">
            <label class="form-label">{{ h }}</label>
            <textarea v-model="reconEditingRow[h]" class="form-textarea" :rows="h === '勾稽公式' ? 3 : 1" style="min-height: 32px; resize: vertical;"></textarea>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showReconEditModal = false">取消</button>
          <button class="btn btn-primary" :disabled="reconSubmitting" @click="handleReconSubmit">{{ reconSubmitting ? '提交中...' : '确认' }}</button>
        </div>
      </div>
    </div>

    <!-- 钩稽公式 删除确认弹窗 -->
    <div v-if="showReconDeleteModal" class="modal-overlay active" @click.self="showReconDeleteModal = false">
      <div class="modal" style="width: 400px;">
        <div class="modal-header">⚠️ 确认删除</div>
        <div class="modal-body">
          <div style="text-align: center; padding: 12px 0;">
            <div style="font-size: 14px; margin-bottom: 8px;">确定要删除该行记录吗？</div>
            <div v-if="reconDeletingRow" style="font-size: 12px; color: var(--text-sub); max-height: 120px; overflow-y: auto; text-align: left; background: #F8FAFC; padding: 8px; border-radius: 6px;">
              <div v-for="h in reconHeaders" :key="h" style="margin-bottom: 2px;">
                <strong>{{ h }}:</strong> {{ reconDeletingRow[h] || '—' }}
              </div>
            </div>
            <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">此操作不可恢复</div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showReconDeleteModal = false">取消</button>
          <button class="btn btn-danger" :disabled="reconDeleting" @click="handleReconDelete">{{ reconDeleting ? '删除中...' : '确认删除' }}</button>
        </div>
      </div>
    </div>

    <!-- ============ 公式编辑器（子标签页，紧邻「钩稽公式」右侧） ============ -->
    <div v-if="activeTab === 'formulaEditor'" class="formula-editor-tab">
      <FormulaEditorView />
    </div>


    <!-- 账务数据提取 编辑/新增弹窗 -->
    <div v-if="showAcctExtEditModal" class="modal-overlay active" @click.self="showAcctExtEditModal = false">
      <div class="modal" style="width: 700px;">
        <div class="modal-header">{{ acctExtEditMode === 'add' ? '＋ 新增记录' : '✏️ 编辑记录' }} — {{ acctExtActiveSheet }}</div>
        <div class="modal-body" style="max-height: 60vh; overflow-y: auto;">
          <div v-for="h in acctExtHeaders" :key="h" class="form-row">
            <label class="form-label">{{ h }}</label>
            <textarea v-model="acctExtEditingRow[h]" class="form-textarea" rows="1" style="min-height: 32px; resize: vertical;"></textarea>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showAcctExtEditModal = false">取消</button>
          <button class="btn btn-primary" :disabled="acctExtSubmitting" @click="handleAcctExtSubmit">{{ acctExtSubmitting ? '提交中...' : '确认' }}</button>
        </div>
      </div>
    </div>

    <!-- 账务数据提取 删除确认弹窗 -->
    <div v-if="showAcctExtDeleteModal" class="modal-overlay active" @click.self="showAcctExtDeleteModal = false">
      <div class="modal" style="width: 400px;">
        <div class="modal-header">⚠️ 确认删除</div>
        <div class="modal-body">
          <div style="text-align: center; padding: 12px 0;">
            <div style="font-size: 14px; margin-bottom: 8px;">确定要删除该行记录吗？</div>
            <div v-if="acctExtDeletingRow" style="font-size: 12px; color: var(--text-sub); max-height: 120px; overflow-y: auto; text-align: left; background: #F8FAFC; padding: 8px; border-radius: 6px;">
              <div v-for="h in acctExtHeaders" :key="h" style="margin-bottom: 2px;">
                <strong>{{ h }}:</strong> {{ acctExtDeletingRow[h] || '—' }}
              </div>
            </div>
            <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">此操作不可恢复</div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showAcctExtDeleteModal = false">取消</button>
          <button class="btn btn-danger" :disabled="acctExtDeleting" @click="handleAcctExtDelete">{{ acctExtDeleting ? '删除中...' : '确认删除' }}</button>
        </div>
      </div>
    </div>

    <!-- 新建规则弹窗（含条件配置器） -->
    <div v-if="showNewRuleModal" class="modal-overlay active" @click.self="cancelNewRule">
      <div class="modal" style="width: 640px;">
        <div class="modal-header">📐 新建规则 — {{ tabMeta[activeTab]?.label }}</div>
        <div class="modal-body">
          <div class="form-row">
            <label class="form-label">规则名称 <span class="required">*</span></label>
            <input v-model="newRule.name" class="form-input" placeholder="输入规则名称" />
          </div>
          <div class="form-row">
            <label class="form-label">规则分类 <span class="required">*</span></label>
            <select v-model="newRule.category" class="form-select">
              <option value="">请选择分类</option>
              <option v-for="child in currentSubCategories()" :key="child.code" :value="child.code">{{ child.name }}</option>
              <option v-if="currentSubCategories().length === 0" :value="tabMeta[activeTab]?.ruleKind">{{ tabMeta[activeTab]?.label }}</option>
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
          <button class="btn" @click="cancelNewRule">取消</button>
          <button class="btn btn-primary" :disabled="creating || !newRule.name || !newRule.category" @click="handleCreateRule">
            {{ creating ? '创建中...' : '创建规则' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 编辑规则弹窗 -->
    <div v-if="showEditRuleModal" class="modal-overlay active" @click.self="cancelEditRule">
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
              <option v-for="child in currentSubCategories()" :key="child.code" :value="child.code">{{ child.name }}</option>
              <option v-if="currentSubCategories().length === 0" :value="tabMeta[activeTab]?.ruleKind">{{ tabMeta[activeTab]?.label }}</option>
            </select>
          </div>
          <div class="form-row">
            <label class="form-label">匹配模式 / 引擎引用</label>
            <input v-model="editRule.pattern" class="form-input" style="font-family: 'SF Mono', monospace;" />
          </div>

          <!-- 分类规则子表字段 -->
          <template v-if="editingRule?.ruleKind === 'classification' && !loadingDetail">
            <div class="form-row">
              <label class="form-label">分类目标</label>
              <select v-model="editRule.classifyTarget" class="form-select">
                <option value="">请选择</option>
                <option value="fund_type">基金类型 (fund_type)</option>
                <option value="report_type">报告类型 (report_type)</option>
              </select>
            </div>
            <div class="form-row">
              <label class="form-label">关键词（逗号分隔，全部命中判定）</label>
              <input v-model="editRule.keywords" class="form-input" placeholder="如：年度报告, 年报" />
            </div>
            <div class="form-row">
              <label class="form-label">输出值（命中后标准值）</label>
              <input v-model="editRule.outputValue" class="form-input" placeholder="如：annual / 货币型" />
            </div>
            <div class="form-row">
              <label class="form-label">
                <input type="checkbox" v-model="editRule.productionEnabled" :disabled="true" />
                生产启用（阶段二默认关闭，需黄金回归通过）
              </label>
            </div>
          </template>

          <div v-if="loadingDetail" style="text-align: center; padding: 20px; color: var(--text-sub);">
            加载详情中...
          </div>
          <div class="form-row">
            <label class="form-label">规则描述</label>
            <textarea v-model="editRule.description" class="form-textarea"></textarea>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="cancelEditRule">取消</button>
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

    <!-- 版本历史弹窗 -->
    <div v-if="showVersionModal" class="modal-overlay active" @click.self="showVersionModal = false">
      <div class="modal" style="width: 680px;">
        <div class="modal-header">📜 版本历史 — {{ editingRule?.name }}</div>
        <div class="modal-body">
          <div v-if="loadingVersions" style="text-align: center; padding: 20px; color: var(--text-sub);">
            加载中...
          </div>
          <template v-else>
            <div class="form-row">
              <label class="form-label">版本列表（{{ versionHistory.length }}）</label>
              <div class="version-list">
                <div
                  v-for="v in versionHistory"
                  :key="v.id"
                  class="version-item"
                  :class="{ 'version-selected': rollbackTargetVersion?.id === v.id }"
                  @click="rollbackTargetVersion = v"
                >
                  <div class="version-header">
                    <span class="version-no">v{{ v.versionNo }}</span>
                    <span class="version-summary">{{ v.changeSummary || '-' }}</span>
                    <span class="version-date">{{ v.createdAt?.slice(0, 19).replace('T', ' ') || '' }}</span>
                  </div>
                  <div v-if="v.changedFields?.length" class="version-fields">
                    变更字段: {{ v.changedFields.join(', ') }}
                  </div>
                </div>
                <div v-if="versionHistory.length === 0" style="color: var(--text-sub); text-align: center; padding: 20px;">
                  暂无版本记录
                </div>
              </div>
            </div>

            <div v-if="approvalHistory.length > 0" class="form-row">
              <label class="form-label">审批记录（{{ approvalHistory.length }}）</label>
              <div class="approval-list">
                <div v-for="a in approvalHistory" :key="a.id" class="approval-item">
                  <span class="approval-action">{{ a.action }}</span>
                  <span :class="'approval-status-' + a.status">{{ a.status }}</span>
                  <span class="approval-reason">{{ a.reason || '-' }}</span>
                  <span class="approval-date">{{ a.createdAt?.slice(0, 19).replace('T', ' ') || '' }}</span>
                </div>
              </div>
            </div>

            <div v-if="rollbackTargetVersion" class="form-row">
              <label class="form-label">
                回滚到 v{{ rollbackTargetVersion.versionNo }}
                <span style="color: var(--danger);">（admin 操作，需填写原因）</span>
              </label>
              <input v-model="rollbackReason" class="form-input" placeholder="请填写回滚原因..." />
            </div>
          </template>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showVersionModal = false">关闭</button>
          <button
            class="btn btn-danger"
            :disabled="!rollbackTargetVersion || !rollbackReason.trim() || rollingBack"
            @click="handleRollback"
          >
            {{ rollingBack ? '回滚中...' : '确认回滚' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
/* 公式编辑器子标签：给定确定高度，让嵌入页面的三栏布局与原独立页一致（内部滚动） */
.formula-editor-tab {
  display: flex;
  flex-direction: column;
  height: calc(100vh - var(--header-height) - 110px);
  min-height: 480px;
}

.action-btns {
  display: flex;
  gap: 6px;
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

/* 头部工具栏 */
.rules-header {
  align-items: flex-start;
  flex-wrap: wrap;
  gap: 12px;
}

.rules-toolbar {
  display: flex;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  width: 100%;
}

.rules-toolbar-left {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}

.rules-toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  margin-left: auto;
}

/* 二级分类筛选 chip */
.sub-cat-chip {
  display: inline-flex;
  align-items: center;
  padding: 4px 12px;
  border-radius: 14px;
  background: var(--bg-base);
  border: 1px solid var(--border);
  font-size: 12px;
  color: var(--text-sub);
  cursor: pointer;
  transition: all 0.15s;
  user-select: none;
}

.sub-cat-chip:hover {
  border-color: var(--primary);
  color: var(--primary);
}

.sub-cat-chip.active {
  background: var(--primary);
  color: white;
  border-color: var(--primary);
}

/* 加载旋转动画 */
.rules-spinner {
  width: 32px;
  height: 32px;
  border: 3px solid var(--border);
  border-top-color: var(--primary);
  border-radius: 50%;
  animation: rules-spin 0.8s linear infinite;
  margin: 0 auto;
}

@keyframes rules-spin {
  to { transform: rotate(360deg); }
}

/* 规则名称截断 */
.rule-name-cell {
  display: inline-block;
  max-width: 320px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: middle;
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

.version-tag {
  font-size: 11px;
  font-family: 'SF Mono', 'Menlo', monospace;
  color: var(--text-sub);
}

/* 版本历史 */
.version-list {
  max-height: 280px;
  overflow-y: auto;
  border: 1px solid var(--border);
  border-radius: 6px;
}

.version-item {
  padding: 10px 14px;
  border-bottom: 1px solid var(--border);
  cursor: pointer;
  transition: background 0.15s;
}

.version-item:hover {
  background: var(--bg-base);
}

.version-item:last-child {
  border-bottom: none;
}

.version-selected {
  background: #DBEAFE;
  border-left: 3px solid var(--primary);
}

.version-header {
  display: flex;
  align-items: center;
  gap: 10px;
  font-size: 13px;
}

.version-no {
  font-weight: 600;
  color: var(--primary);
  min-width: 40px;
}

.version-summary {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.version-date {
  font-size: 11px;
  color: var(--text-sub);
  font-family: 'SF Mono', monospace;
}

.version-fields {
  font-size: 11px;
  color: var(--text-sub);
  margin-top: 4px;
  margin-left: 50px;
}

.approval-list {
  max-height: 150px;
  overflow-y: auto;
}

.approval-item {
  display: flex;
  align-items: center;
  gap: 10px;
  padding: 6px 0;
  font-size: 12px;
  border-bottom: 1px solid var(--border);
}

.approval-action {
  font-weight: 600;
  min-width: 60px;
}

.approval-status-approved {
  color: #16A34A;
  font-weight: 600;
}

.approval-status-pending {
  color: #D97706;
}

.approval-status-rejected {
  color: #DC2626;
}

.approval-reason {
  flex: 1;
  color: var(--text-sub);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.approval-date {
  font-size: 11px;
  color: var(--text-sub);
}

.btn-danger {
  background: #DC2626;
  color: white;
  border-color: #DC2626;
}

.btn-danger:hover:not(:disabled) {
  background: #B91C1C;
}

/* 基金信息模块样式 */
.fund-info-sheet-select {
  padding: 4px 8px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  font-size: 12px;
  font-family: inherit;
  outline: none;
  background: white;
  height: 28px;
  max-width: 180px;
  cursor: pointer;
}

.fund-info-sheet-select:focus {
  border-color: var(--primary);
}

.fund-info-search-input {
  width: 220px;
  padding: 4px 10px;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  font-size: 12px;
  font-family: inherit;
  outline: none;
  background: white;
  height: 28px;
  box-sizing: border-box;
}

.fund-info-search-input:focus {
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.1);
}

.fund-info-pagination {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding-top: 12px;
  border-top: 1px solid var(--border);
  margin-top: 8px;
}

.fund-info-pagination .pagination-info {
  font-size: 12px;
  color: var(--text-sub);
}

.fund-info-pagination .pagination-controls {
  display: flex;
  gap: 8px;
  align-items: center;
}

.fund-info-pagination .pagination-current {
  font-size: 12px;
  color: var(--text-sub);
  min-width: 60px;
  text-align: center;
}

.fund-info-pagination .pagination-page-btn {
  min-width: 32px;
  padding: 4px 8px;
  text-align: center;
  font-size: 12px;
}

.fund-info-pagination .pagination-page-active {
  background: var(--primary);
  color: white;
  border-color: var(--primary);
  cursor: default;
}

.fund-info-pagination .pagination-ellipsis {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 24px;
  color: var(--text-sub);
  font-size: 12px;
  user-select: none;
}

.fund-info-pagination .pagination-ellipsis-clickable {
  cursor: pointer;
  border-radius: var(--radius-sm);
  padding: 4px 6px;
}

.fund-info-pagination .pagination-ellipsis-clickable:hover {
  background: var(--bg-base);
  color: var(--text-main);
}

/* 表格提取规则模块样式 */
.ext-table-container {
  overflow-x: auto;
}

.ext-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.ext-table th {
  background: var(--bg-base);
  padding: 8px 10px;
  text-align: left;
  font-weight: 600;
  color: var(--text-sub);
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
  position: sticky;
  top: 0;
  z-index: 1;
}

.ext-table td {
  padding: 8px 10px;
  border-bottom: 1px solid var(--border);
  vertical-align: top;
}

.ext-table tr:hover td {
  background: #FAFBFC;
}

.ext-table .ext-col-name {
  min-width: 400px;
}

.ext-cell-name {
  background: #F8FAFC;
}

.ext-name-cell {
  display: block;
  word-break: break-all;
  white-space: normal;
  font-weight: 500;
  color: var(--primary);
}

.ext-keyword-cell {
  display: inline-block;
  max-width: 240px;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  vertical-align: top;
  color: var(--text-sub);
  font-size: 11px;
}

/* 响应式 */
@media (max-width: 768px) {
  .rules-toolbar {
    flex-direction: column;
    align-items: stretch;
    gap: 8px;
  }

  .rules-toolbar-right {
    margin-left: 0;
  }

  .rule-name-cell {
    max-width: 160px;
  }
}
</style>
