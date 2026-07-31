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
import { getActivePinia } from 'pinia'
import { useAppStore } from '@/stores/app'
import {
  listTextAuditRules, createTextAuditRule, updateTextAuditRule, deleteTextAuditRule,
  batchImportBannedWords,
  listTextAuditPromptSegments, createTextAuditPromptSegment,
  updateTextAuditPromptSegment, deleteTextAuditPromptSegment,
  listTextAuditExecParams, updateTextAuditExecParams, deleteTextAuditExecParam,
  previewTextAuditPrompt,
  type TextAuditRule, type TextAuditPromptSegment, type TextAuditExecParam,
  type TextAuditPromptPreview,
} from '@/api/textAuditConfig'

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
type TabKey = 'classification' | 'fundInfo' | 'extraction' | 'reconciliation' | 'accountExtraction' | string
type RuleTabKey = 'classification' | 'accountExtraction' | string

const FALLBACK_TAB_META: Record<string, { label: string; icon: string; ruleKind?: string }> = {
  classification: { label: '报告分类', icon: '🏷️', ruleKind: 'classification' },
  fundInfo: { label: '基金信息', icon: '📊' },
  extraction: { label: '数据提取', icon: '📝' },
  reconciliation: { label: '钩稽公式', icon: '🔗', ruleKind: 'reconciliation' },
  formulaEditor: { label: '公式编辑器', icon: '🧮' },
  accountExtraction: { label: '账务提取', icon: '💰', ruleKind: 'accountExtraction' },
  textAudit: { label: '文字审核', icon: '✍️' },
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
  rules.value.forEach(r => r.selected = selectAll.value)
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
  // 数据提取 tab 不走规则列表逻辑（改为展示表格提取规则表 Excel）
  if (activeTab.value === 'extraction') {
    loadExtractionRules()
    return
  }
  // 钩稽公式 tab 不走规则列表逻辑（改为展示勾稽规则表 Excel）
  if (activeTab.value === 'reconciliation') {
    loadReconRules()
    return
  }
  // 账务提取 tab 不走规则列表逻辑（改为展示账务数据提取规则表）
  if (activeTab.value === 'accountExtraction') {
    loadAcctExtRules()
    return
  }
  // 公式编辑器 tab 为独立功能组件，不走规则列表逻辑
  if (activeTab.value === 'formulaEditor') {
    return
  }
  // 文字审核 tab 走独立配置接口（/api/text-audit-config），不走统一规则列表
  if (activeTab.value === 'textAudit') {
    loadTextAudit()
    // 直达 textAudit（或视图状态恢复）且子面板为提示词时，补齐首次预览
    if (textAuditSubPanel.value === 'prompts' && !textAuditPreview.value) {
      loadTextAuditPreview()
    }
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
    if (acctExtSheets.value.length > 0 && !acctExtActiveSheet.value) {
      acctExtActiveSheet.value = acctExtSheets.value[0].name
    }
  } catch (e) {
    console.warn('加载账务数据提取规则 sheet 列表失败', e)
    acctExtSheets.value = []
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

// ============ 文字审核模块（通道 C 配置，对接 /api/text-audit-config） ============
// 权限：rule_admin 及以上可写，其余角色只读（后端鉴权为最终防线）
// 测试环境无 pinia 实例时按只读处理
const appStore = getActivePinia() ? useAppStore() : null
const TEXT_AUDIT_ROLE_LEVEL: Record<string, number> = { admin: 4, rule_admin: 3, reviewer: 2, auditor: 1, fund_accountant: 1 }
const canEditTextAudit = computed(() => (TEXT_AUDIT_ROLE_LEVEL[appStore?.currentUser?.role ?? ''] ?? 0) >= 3)

const TEXT_AUDIT_REPORT_TYPES = [
  { value: '', label: '全局默认' },
  { value: 'annual', label: '年报' },
  { value: 'semi', label: '半年报' },
  { value: 'quarterly', label: '季报' },
]
const TEXT_AUDIT_SUB_PANELS = [
  { key: 'dimensions', label: '审核维度' },
  { key: 'sections', label: '章节专项要求' },
  { key: 'bannedWords', label: '禁用词库' },
  { key: 'prompts', label: '提示词与参数' },
]
const TEXT_AUDIT_DIMENSION_LABELS: Record<string, string> = {
  disclosure_completeness: '法定披露完整性',
  text_compliance: '文字表述合规性',
  risk_disclosure: '风险提示充分性',
  format_norm: '格式规范性',
  semantic_consistency: '语义一致性',
}
const TEXT_AUDIT_SECTION_LABELS: Record<string, string> = {
  sec1: '重要提示章节',
  sec2: '基金简介章节',
  sec3: '主要财务指标/净值表现章节',
  sec4: '管理人报告章节',
  sec5: '投资组合报告章节',
  sec6: '开放式基金份额变动章节',
  sec7: '其他重要信息',
}
const TEXT_AUDIT_SEGMENT_LABELS: Record<string, string> = {
  role_instruction: '角色指令',
  cross_check_instruction: '交叉审核指令',
  dimension_extra: '维度附加说明',
}
const TEXT_AUDIT_SEGMENT_PLACEHOLDER_HINTS: Record<string, string> = {
  role_instruction: '该片段不允许使用占位符',
  cross_check_instruction: '可用占位符：{section_summaries}',
  dimension_extra: '可用占位符：{dimension_code}、{dimension_name}、{dimension_description}',
}
const TEXT_AUDIT_SEGMENT_MAX_CHARS = 4000
const TEXT_AUDIT_SEVERITIES = [
  { value: 'danger', label: '严重' },
  { value: 'warning', label: '警告' },
  { value: 'info', label: '提示' },
]
// 与后端 EXEC_PARAM_SPECS 对齐的范围约束
const TEXT_AUDIT_EXEC_PARAM_DEFS: { key: string; label: string; min: number; max: number | null; step: number; hint: string }[] = [
  { key: 'confidence_downgrade_threshold', label: '置信度降级阈值', min: 0, max: 1, step: 0.05, hint: '低于该置信度的问题自动降级，取值 (0, 1)' },
  { key: 'section_max_chars', label: '章节最大字符数', min: 1, max: null, step: 100, hint: '单章节送审文本截断上限' },
  { key: 'section_timeout_sec', label: '章节审核超时（秒）', min: 1, max: null, step: 10, hint: '必须大于 LLM 调用超时' },
  { key: 'llm_call_timeout_sec', label: 'LLM 调用超时（秒）', min: 1, max: null, step: 5, hint: '必须小于章节审核超时' },
  { key: 'section_max_retries', label: '章节最大重试次数', min: 0, max: null, step: 1, hint: 'LLM 调用失败后的重试上限' },
  { key: 'cross_check_max_sections', label: '交叉审核最大章节数', min: 1, max: null, step: 1, hint: '参与跨章节一致性审核的章节上限' },
  { key: 'cross_check_excerpt_chars', label: '交叉审核摘要字符数', min: 1, max: null, step: 50, hint: '交叉审核每章节摘要截断长度' },
]
// 与后端 get_builtin_snapshot().exec_params 一致的兜底默认值
const TEXT_AUDIT_BUILTIN_EXEC_PARAMS: Record<string, number> = {
  confidence_downgrade_threshold: 0.6,
  section_max_chars: 6000,
  section_timeout_sec: 120,
  llm_call_timeout_sec: 60,
  section_max_retries: 1,
  cross_check_max_sections: 10,
  cross_check_excerpt_chars: 500,
}

const textAuditReportType = ref('')
const textAuditSubPanel = ref('dimensions')
const textAuditRules = ref<TextAuditRule[]>([])
const textAuditSegments = ref<TextAuditPromptSegment[]>([])
const textAuditExecParams = ref<TextAuditExecParam[]>([])
const textAuditLoading = ref(false)
const textAuditError = ref('')

const textAuditReportTypeLabel = computed(() =>
  TEXT_AUDIT_REPORT_TYPES.find(t => t.value === textAuditReportType.value)?.label || '',
)
const textAuditDimensions = computed(() => textAuditRules.value.filter(r => r.ruleType === 'dimension'))
const textAuditSectionRules = computed(() => textAuditRules.value.filter(r => r.ruleType === 'section_requirement'))
const textAuditBannedWords = computed(() => textAuditRules.value.filter(r => r.ruleType === 'banned_word'))

async function loadTextAudit() {
  textAuditLoading.value = true
  textAuditError.value = ''
  try {
    const [rulesRes, segmentsRes, execRes] = await Promise.all([
      listTextAuditRules(textAuditReportType.value),
      listTextAuditPromptSegments(textAuditReportType.value),
      listTextAuditExecParams(textAuditReportType.value),
    ])
    textAuditRules.value = rulesRes.items
    textAuditSegments.value = segmentsRes.items
    textAuditExecParams.value = execRes.items
    syncTextAuditExecDraft()
  } catch (e: any) {
    textAuditError.value = e?.response?.data?.detail?.message || '加载文字审核配置失败，请稍后重试'
  } finally {
    textAuditLoading.value = false
  }
}

function handleTextAuditReportTypeChange(value: string) {
  if (textAuditReportType.value === value) return
  textAuditReportType.value = value
}

function handleTextAuditSubPanelChange(key: string) {
  textAuditSubPanel.value = key
}

// ---- 通用写操作：reason 弹窗（所有写接口必填非空 reason）+ 409 重载 ----
const showTextAuditReasonModal = ref(false)
const textAuditReason = ref('')
const textAuditReasonTitle = ref('')
const textAuditSubmitting = ref(false)
let textAuditPendingAction: (() => Promise<void>) | null = null

function openTextAuditReasonModal(title: string, action: () => Promise<void>) {
  textAuditReasonTitle.value = title
  textAuditReason.value = ''
  textAuditPendingAction = action
  showTextAuditReasonModal.value = true
}

async function handleTextAuditReasonConfirm() {
  if (!textAuditReason.value.trim() || !textAuditPendingAction) return
  textAuditSubmitting.value = true
  try {
    await textAuditPendingAction()
    showTextAuditReasonModal.value = false
    textAuditPendingAction = null
  } catch {
    // 具体错误已在 action 内 toast（409 会触发重新加载）
  } finally {
    textAuditSubmitting.value = false
  }
}

function handleTextAuditWriteError(e: any, fallback: string) {
  const detail = e?.response?.data?.detail
  // 仅乐观锁版本冲突走重载；DUPLICATE_CODE 等其余 409 与 400 一样展示后端 message
  if (e?.response?.status === 409 && detail?.code === 'VERSION_CONFLICT') {
    // 草稿 version 已过期，保留行内编辑态只会反复 409：退出编辑并加载最新配置
    textAuditEditingRuleId.value = ''
    textAuditEditingSegmentId.value = ''
    toast?.error?.('配置已被他人修改，已加载最新配置，请重新编辑后再保存')
    loadTextAudit()
    return
  }
  toast?.error?.(detail?.message || fallback)
}

// ---- 规则（维度 / 章节专项要求 / 禁用词）编辑 ----
const textAuditEditingRuleId = ref('')
const textAuditRuleDraft = ref({
  name: '',
  content: '',
  defaultSeverity: 'warning',
  enabled: true,
  sortOrder: 0,
  version: 0,
})

function openTextAuditRuleEdit(row: TextAuditRule) {
  textAuditEditingRuleId.value = row.id
  textAuditRuleDraft.value = {
    name: row.name,
    content: row.content,
    defaultSeverity: row.defaultSeverity,
    enabled: row.enabled,
    sortOrder: row.sortOrder,
    version: row.version,
  }
}

function cancelTextAuditRuleEdit() {
  textAuditEditingRuleId.value = ''
}

function handleTextAuditRuleSave(row: TextAuditRule) {
  openTextAuditReasonModal(`保存修改 — ${row.name}`, async () => {
    try {
      await updateTextAuditRule(row.id, {
        name: textAuditRuleDraft.value.name,
        content: textAuditRuleDraft.value.content,
        defaultSeverity: textAuditRuleDraft.value.defaultSeverity,
        enabled: textAuditRuleDraft.value.enabled,
        sortOrder: textAuditRuleDraft.value.sortOrder,
        expectedVersion: textAuditRuleDraft.value.version,
        reason: textAuditReason.value.trim(),
      })
      toast?.success?.('已保存')
      textAuditEditingRuleId.value = ''
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '保存失败')
      throw e
    }
  })
}

function handleTextAuditRuleOverride(row: TextAuditRule) {
  openTextAuditReasonModal(`覆盖全局配置 — ${row.name}`, async () => {
    try {
      await createTextAuditRule({
        ruleType: row.ruleType,
        code: row.code,
        name: row.name,
        content: row.content,
        defaultSeverity: row.defaultSeverity,
        reportType: textAuditReportType.value,
        enabled: row.enabled,
        sortOrder: row.sortOrder,
        reason: textAuditReason.value.trim(),
      })
      toast?.success?.('已创建当前报告类型的覆盖配置，可直接编辑')
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '覆盖失败')
      throw e
    }
  })
}

function handleTextAuditRuleRestore(row: TextAuditRule) {
  openTextAuditReasonModal(`恢复继承全局配置 — ${row.name}`, async () => {
    try {
      await deleteTextAuditRule(row.id, textAuditReason.value.trim())
      toast?.success?.('已恢复继承全局配置')
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '恢复继承失败')
      throw e
    }
  })
}

// ---- 禁用词：单个新增 / 批量导入 ----
const newBannedWord = ref({ word: '', content: '', defaultSeverity: 'warning' })

function handleAddBannedWord() {
  const word = newBannedWord.value.word.trim()
  if (!word) return
  openTextAuditReasonModal(`新增禁用词 — ${word}`, async () => {
    try {
      await createTextAuditRule({
        ruleType: 'banned_word',
        code: word,
        name: word,
        content: newBannedWord.value.content.trim() || '人工添加禁用词',
        defaultSeverity: newBannedWord.value.defaultSeverity,
        reportType: textAuditReportType.value,
        enabled: true,
        sortOrder: 0,
        reason: textAuditReason.value.trim(),
      })
      toast?.success?.('禁用词已添加')
      newBannedWord.value = { word: '', content: '', defaultSeverity: 'warning' }
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '添加禁用词失败')
      throw e
    }
  })
}

const bannedWordImportText = ref('')

function handleBannedWordBatchImport() {
  if (!bannedWordImportText.value.trim()) return
  openTextAuditReasonModal('批量导入禁用词', async () => {
    try {
      const result = await batchImportBannedWords({
        text: bannedWordImportText.value,
        reportType: textAuditReportType.value,
        reason: textAuditReason.value.trim(),
      })
      toast?.success?.(`导入完成：新建 ${result.created.length} 个，跳过已存在 ${result.skipped.length} 个`)
      bannedWordImportText.value = ''
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '批量导入失败')
      throw e
    }
  })
}

// ---- Prompt 片段编辑 ----
const textAuditEditingSegmentId = ref('')
const textAuditSegmentDraft = ref({ templateText: '', enabled: true, version: 0 })

// 类型作用域下，全局片段行是否已被同 key 的类型行覆盖
function textAuditSegmentOverridden(seg: TextAuditPromptSegment): boolean {
  if (textAuditReportType.value === '' || seg.reportType !== '') return false
  return textAuditSegments.value.some(s =>
    s.reportType === textAuditReportType.value &&
    s.segmentKey === seg.segmentKey &&
    s.dimensionCode === seg.dimensionCode,
  )
}

function openTextAuditSegmentEdit(seg: TextAuditPromptSegment) {
  textAuditEditingSegmentId.value = seg.id
  textAuditSegmentDraft.value = {
    templateText: seg.templateText,
    enabled: seg.enabled,
    version: seg.version,
  }
}

function cancelTextAuditSegmentEdit() {
  textAuditEditingSegmentId.value = ''
}

function handleTextAuditSegmentSave(seg: TextAuditPromptSegment) {
  const label = TEXT_AUDIT_SEGMENT_LABELS[seg.segmentKey] || seg.segmentKey
  openTextAuditReasonModal(`保存片段 — ${label}`, async () => {
    try {
      await updateTextAuditPromptSegment(seg.id, {
        templateText: textAuditSegmentDraft.value.templateText,
        enabled: textAuditSegmentDraft.value.enabled,
        expectedVersion: textAuditSegmentDraft.value.version,
        reason: textAuditReason.value.trim(),
      })
      toast?.success?.('片段已保存')
      textAuditEditingSegmentId.value = ''
      await loadTextAudit()
      loadTextAuditPreview()
    } catch (e) {
      handleTextAuditWriteError(e, '保存片段失败')
      throw e
    }
  })
}

function handleTextAuditSegmentOverride(seg: TextAuditPromptSegment) {
  openTextAuditReasonModal('覆盖全局片段', async () => {
    try {
      await createTextAuditPromptSegment({
        segmentKey: seg.segmentKey,
        dimensionCode: seg.dimensionCode,
        templateText: seg.templateText,
        reportType: textAuditReportType.value,
        enabled: seg.enabled,
        reason: textAuditReason.value.trim(),
      })
      toast?.success?.('已创建当前报告类型的覆盖片段，可直接编辑')
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '覆盖失败')
      throw e
    }
  })
}

function handleTextAuditSegmentRestore(seg: TextAuditPromptSegment) {
  openTextAuditReasonModal('恢复继承全局片段', async () => {
    try {
      await deleteTextAuditPromptSegment(seg.id, textAuditReason.value.trim())
      toast?.success?.('已恢复继承全局片段')
      await loadTextAudit()
      loadTextAuditPreview()
    } catch (e) {
      handleTextAuditWriteError(e, '恢复继承失败')
      throw e
    }
  })
}

// ---- 执行参数 ----
const textAuditExecDraft = ref<Record<string, number>>({ ...TEXT_AUDIT_BUILTIN_EXEC_PARAMS })

// 生效值：类型行 → 全局行 → 内置默认
function textAuditExecEffective(key: string): { value: number; source: 'type' | 'global' | 'builtin' } {
  if (textAuditReportType.value !== '') {
    const typeRow = textAuditExecParams.value.find(p => p.key === key && p.reportType === textAuditReportType.value)
    if (typeRow) return { value: Number(typeRow.value), source: 'type' }
  }
  const globalRow = textAuditExecParams.value.find(p => p.key === key && p.reportType === '')
  if (globalRow) return { value: Number(globalRow.value), source: 'global' }
  return { value: TEXT_AUDIT_BUILTIN_EXEC_PARAMS[key], source: 'builtin' }
}

function syncTextAuditExecDraft() {
  const next: Record<string, number> = {}
  for (const def of TEXT_AUDIT_EXEC_PARAM_DEFS) {
    next[def.key] = textAuditExecEffective(def.key).value
  }
  textAuditExecDraft.value = next
}

function textAuditExecDirty(key: string): boolean {
  return textAuditExecDraft.value[key] !== textAuditExecEffective(key).value
}

const textAuditExecAnyDirty = computed(() =>
  TEXT_AUDIT_EXEC_PARAM_DEFS.some(def => textAuditExecDirty(def.key)),
)

function handleTextAuditExecSave() {
  const dirtyDefs = TEXT_AUDIT_EXEC_PARAM_DEFS.filter(def => textAuditExecDirty(def.key))
  if (dirtyDefs.length === 0) return
  // v-model.number 空值会得到 ''，直接提交会被后端 422：保存前阻断并指出具体参数
  const invalidDef = dirtyDefs.find(def => {
    const v = textAuditExecDraft.value[def.key]
    return typeof v !== 'number' || !Number.isFinite(v)
  })
  if (invalidDef) {
    toast?.error?.(`参数「${invalidDef.label}」（${invalidDef.key}）的值无效，请输入数字`)
    return
  }
  const updates = dirtyDefs
    .map(def => {
      // upsert：目标作用域已有行则带乐观锁版本，无行则创建
      const scopeRow = textAuditExecParams.value.find(
        p => p.key === def.key && p.reportType === textAuditReportType.value,
      )
      const item: { key: string; value: number; expectedVersion?: number } = {
        key: def.key,
        value: textAuditExecDraft.value[def.key],
      }
      if (scopeRow) item.expectedVersion = scopeRow.version
      return item
    })
  openTextAuditReasonModal('保存执行参数', async () => {
    try {
      await updateTextAuditExecParams({
        updates,
        reportType: textAuditReportType.value,
        reason: textAuditReason.value.trim(),
      })
      toast?.success?.('执行参数已保存')
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '保存执行参数失败')
      throw e
    }
  })
}

function handleTextAuditExecRestore(key: string) {
  openTextAuditReasonModal(`恢复继承 — ${key}`, async () => {
    try {
      await deleteTextAuditExecParam(key, textAuditReportType.value, textAuditReason.value.trim())
      toast?.success?.('已恢复继承全局/内置值')
      await loadTextAudit()
    } catch (e) {
      handleTextAuditWriteError(e, '恢复继承失败')
      throw e
    }
  })
}

// ---- Prompt 预览（仅反映已保存配置，500ms 防抖；章节标题/正文为后端占位常量） ----
const textAuditPreviewSection = ref('sec1')
const textAuditPreview = ref<TextAuditPromptPreview | null>(null)
const textAuditPreviewLoading = ref(false)

const loadTextAuditPreview = debounce(async () => {
  if (activeTab.value !== 'textAudit') return
  textAuditPreviewLoading.value = true
  try {
    textAuditPreview.value = await previewTextAuditPrompt(textAuditReportType.value, textAuditPreviewSection.value)
  } catch (e) {
    console.warn('加载 prompt 预览失败', e)
    textAuditPreview.value = null
  } finally {
    textAuditPreviewLoading.value = false
  }
}, 500)

watch(textAuditReportType, () => {
  if (isHydrating.value || activeTab.value !== 'textAudit') return
  loadTextAudit()
})

watch([textAuditReportType, textAuditPreviewSection], () => {
  if (isHydrating.value) return
  if (activeTab.value === 'textAudit' && textAuditSubPanel.value === 'prompts') {
    loadTextAuditPreview()
  }
})

watch(textAuditSubPanel, key => {
  if (isHydrating.value) return
  if (activeTab.value === 'textAudit' && key === 'prompts') {
    loadTextAuditPreview()
  }
})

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
  columnVisibility: extColumnVisibility
}, {
  immediateKeys: ['activeSheet', 'page']
})
const saveReconState = bindStateToConfig('reconciliation', {
  activeSheet: reconActiveSheet,
  page: reconPage,
  search: reconSearch,
  columnVisibility: reconColumnVisibility
}, {
  immediateKeys: ['activeSheet', 'page']
})
const saveAcctExtState = bindStateToConfig('accountExtraction', {
  activeSheet: acctExtActiveSheet,
  page: acctExtPage,
  search: acctExtSearch,
  columnVisibility: acctExtColumnVisibility
}, {
  immediateKeys: ['activeSheet', 'page']
})
const saveTextAuditState = bindStateToConfig('textAudit', {
  reportType: textAuditReportType,
  activeSubPanel: textAuditSubPanel
}, {
  immediateKeys: ['reportType', 'activeSubPanel']
})

onMounted(async () => {
  await loadPageModules(FALLBACK_TAB_META as any)
  tabMeta.value = withFormulaEditorTab(tabMeta.value)
  if (!tabMeta.value[activeTab.value]) {
    activeTab.value = Object.keys(tabMeta.value)[0] || 'classification'
  }

  await loadPageStates({
    '_global': saveGlobalState,
    'classification': saveClassificationState,
    'fundInfo': saveFundInfoState,
    'extraction': saveExtractionState,
    'reconciliation': saveReconState,
    'accountExtraction': saveAcctExtState,
    'textAudit': saveTextAuditState
  })

  // 支持通过 ?tab=xxx 定位子标签（如 /formula-editor 重定向而来）
  const queryTab = route?.query?.tab
  if (typeof queryTab === 'string' && tabMeta.value[queryTab]) {
    activeTab.value = queryTab
  }

  await loadCategoryTree()
  loadRules()
  loadFundInfoSheets()
  loadExtSheets()
  loadReconSheets()
  loadAcctExtSheets()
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
        <span class="card-title">表格提取规则表 ({{ extTotal }} 条)</span>
        <div class="rules-toolbar">
          <div class="rules-toolbar-left">
            <span
              v-for="s in extSheets"
              :key="s.name"
              class="sub-cat-chip"
              :class="{ active: extActiveSheet === s.name }"
              @click="handleExtSheetChip(s.name)"
            >{{ s.name }} ({{ s.rows }})</span>
          </div>
          <div class="rules-toolbar-right">
            <button class="btn btn-sm" :disabled="extImporting" @click="handleExtImportClick">{{ extImporting ? '导入中...' : '📥 导入' }}</button>
            <input ref="extFileInput" type="file" accept=".xlsx,.xls" style="display: none;" @change="handleExtImport" />
            <button class="btn btn-sm" :disabled="extLoading" @click="handleExtExport">📤 导出</button>
            <button class="btn btn-sm btn-primary" @click="openExtAddModal">＋ 新增</button>
          </div>
        </div>
      </div>

      <!-- 搜索筛选栏 -->
      <div class="filter-bar">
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
      </div>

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

    <!-- ============ 账务数据提取模块（读取 docs/rule_engine/账务数据提取规则表.xlsx） ============ -->
    <div v-if="activeTab === 'accountExtraction'" class="card">
      <div class="card-header rules-header">
        <span class="card-title">账务数据提取规则表 ({{ acctExtTotal }} 条)</span>
        <div class="rules-toolbar">
          <div class="rules-toolbar-left">
            <span
              v-for="s in acctExtSheets"
              :key="s.name"
              class="sub-cat-chip"
              :class="{ active: acctExtActiveSheet === s.name }"
              @click="handleAcctExtSheetChip(s.name)"
            >{{ s.name }} ({{ s.rows }})</span>
          </div>
          <div class="rules-toolbar-right">
            <button class="btn btn-sm" :disabled="acctExtImporting" @click="handleAcctExtImportClick">{{ acctExtImporting ? '导入中...' : '📥 导入' }}</button>
            <input ref="acctExtFileInput" type="file" accept=".xlsx,.xls" style="display: none;" @change="handleAcctExtImport" />
            <button class="btn btn-sm" :disabled="acctExtLoading" @click="handleAcctExtExport">📤 导出</button>
            <button class="btn btn-sm btn-primary" @click="openAcctExtAddModal">＋ 新增</button>
          </div>
        </div>
      </div>

      <!-- 搜索筛选栏 -->
      <div class="filter-bar">
        <input v-model="acctExtSearch" type="text" placeholder="搜索字段或科目..." @keydown.enter="handleAcctExtSearch" />
        <button class="btn btn-sm" @click="handleAcctExtSearch">🔍 搜索</button>
      </div>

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

    <!-- ============ 文字审核模块（通道 C 配置） ============ -->
    <div v-if="activeTab === 'textAudit'" class="card">
      <div class="card-header rules-header">
        <span class="card-title">文字审核配置（通道 C）</span>
        <div class="rules-toolbar">
          <div class="rules-toolbar-left">
            <span
              v-for="rt in TEXT_AUDIT_REPORT_TYPES"
              :key="rt.value || 'global'"
              class="sub-cat-chip"
              :class="{ active: textAuditReportType === rt.value }"
              @click="handleTextAuditReportTypeChange(rt.value)"
            >{{ rt.label }}</span>
          </div>
          <div class="rules-toolbar-right">
            <span v-if="!canEditTextAudit" class="text-audit-readonly-hint">只读模式（rule_admin 及以上可编辑）</span>
            <span v-else-if="textAuditReportType !== ''" class="text-audit-scope-hint">当前为「{{ textAuditReportTypeLabel }}」覆盖作用域</span>
          </div>
        </div>
      </div>

      <!-- 子面板切换 -->
      <div class="filter-bar text-audit-subbar">
        <span
          v-for="p in TEXT_AUDIT_SUB_PANELS"
          :key="p.key"
          class="sub-cat-chip"
          :class="{ active: textAuditSubPanel === p.key }"
          @click="handleTextAuditSubPanelChange(p.key)"
        >{{ p.label }}</span>
      </div>

      <!-- 加载态 -->
      <div v-if="textAuditLoading" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div class="rules-spinner"></div>
        <div style="margin-top: 12px;">加载中...</div>
      </div>

      <!-- 错误态 -->
      <div v-else-if="textAuditError" style="text-align: center; padding: 40px; color: var(--text-sub);">
        <div style="font-size: 32px; margin-bottom: 8px;">⚠️</div>
        <div style="margin-bottom: 12px;">{{ textAuditError }}</div>
        <button class="btn btn-sm btn-primary" @click="loadTextAudit">重新加载</button>
      </div>

      <template v-else>
        <!-- ============ 审核维度 ============ -->
        <div v-if="textAuditSubPanel === 'dimensions'" class="table-container ext-table-container">
          <table class="ext-table">
            <thead>
              <tr>
                <th style="width: 150px;">维度</th>
                <th style="width: 160px;">名称</th>
                <th>审核内容描述</th>
                <th style="width: 90px;">默认级别</th>
                <th style="width: 60px;">排序</th>
                <th style="width: 70px;">状态</th>
                <th v-if="canEditTextAudit" style="width: 170px;">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="textAuditDimensions.length === 0">
                <td :colspan="canEditTextAudit ? 7 : 6" style="text-align: center; color: var(--text-sub); padding: 24px;">暂无维度配置</td>
              </tr>
              <tr
                v-for="row in textAuditDimensions"
                :key="row.id"
                :class="{ 'text-audit-inherited': row.inherited, 'text-audit-overridden': row.inherited && row.effective === false }"
              >
                <td>
                  <span class="mono">{{ TEXT_AUDIT_DIMENSION_LABELS[row.code] || row.code }}</span>
                  <div v-if="row.inherited" class="text-audit-scope-tag">{{ row.effective === false ? '已被覆盖' : '继承自全局' }}</div>
                </td>
                <template v-if="textAuditEditingRuleId === row.id">
                  <td><input v-model="textAuditRuleDraft.name" class="form-input" /></td>
                  <td><textarea v-model="textAuditRuleDraft.content" class="form-textarea" rows="2"></textarea></td>
                  <td>
                    <select v-model="textAuditRuleDraft.defaultSeverity" class="form-select">
                      <option v-for="s in TEXT_AUDIT_SEVERITIES" :key="s.value" :value="s.value">{{ s.label }}</option>
                    </select>
                  </td>
                  <td><input v-model.number="textAuditRuleDraft.sortOrder" type="number" class="form-input text-audit-num-input" /></td>
                  <td><label class="text-audit-enabled-check"><input type="checkbox" v-model="textAuditRuleDraft.enabled" /> 启用</label></td>
                  <td v-if="canEditTextAudit">
                    <div class="action-btns">
                      <button class="btn btn-sm btn-primary" @click="handleTextAuditRuleSave(row)">保存</button>
                      <button class="btn btn-sm" @click="cancelTextAuditRuleEdit">取消</button>
                    </div>
                  </td>
                </template>
                <template v-else>
                  <td><span :title="row.name">{{ row.name }}</span></td>
                  <td><span class="ext-keyword-cell" :title="row.content">{{ row.content || '—' }}</span></td>
                  <td>
                    <span class="tag" :class="'tag-' + row.defaultSeverity">{{ row.defaultSeverity === 'danger' ? '严重' : row.defaultSeverity === 'warning' ? '警告' : '提示' }}</span>
                  </td>
                  <td><span class="mono">{{ row.sortOrder }}</span></td>
                  <td>
                    <span :class="row.enabled ? 'tag tag-success' : 'tag tag-skip'">{{ row.enabled ? '启用' : '停用' }}</span>
                  </td>
                  <td v-if="canEditTextAudit">
                    <div class="action-btns">
                      <template v-if="row.inherited">
                        <button v-if="row.effective !== false" class="btn btn-sm" @click="handleTextAuditRuleOverride(row)">覆盖</button>
                      </template>
                      <template v-else>
                        <button class="btn btn-sm" @click="openTextAuditRuleEdit(row)">编辑</button>
                        <button v-if="row.reportType !== ''" class="btn btn-sm btn-danger-text" @click="handleTextAuditRuleRestore(row)">恢复继承</button>
                      </template>
                    </div>
                  </td>
                </template>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- ============ 章节专项要求 ============ -->
        <div v-if="textAuditSubPanel === 'sections'" class="table-container ext-table-container">
          <table class="ext-table">
            <thead>
              <tr>
                <th style="width: 220px;">章节</th>
                <th style="width: 160px;">名称</th>
                <th>专项要求</th>
                <th style="width: 70px;">状态</th>
                <th v-if="canEditTextAudit" style="width: 170px;">操作</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="textAuditSectionRules.length === 0">
                <td :colspan="canEditTextAudit ? 5 : 4" style="text-align: center; color: var(--text-sub); padding: 24px;">暂无章节专项要求</td>
              </tr>
              <tr
                v-for="row in textAuditSectionRules"
                :key="row.id"
                :class="{ 'text-audit-inherited': row.inherited, 'text-audit-overridden': row.inherited && row.effective === false }"
              >
                <td>
                  <span class="tag tag-primary">{{ row.code }}</span>
                  <span style="margin-left: 6px;">{{ TEXT_AUDIT_SECTION_LABELS[row.code] || '' }}</span>
                  <div v-if="row.inherited" class="text-audit-scope-tag">{{ row.effective === false ? '已被覆盖' : '继承自全局' }}</div>
                </td>
                <template v-if="textAuditEditingRuleId === row.id">
                  <td><input v-model="textAuditRuleDraft.name" class="form-input" /></td>
                  <td><textarea v-model="textAuditRuleDraft.content" class="form-textarea" rows="2"></textarea></td>
                  <td><label class="text-audit-enabled-check"><input type="checkbox" v-model="textAuditRuleDraft.enabled" /> 启用</label></td>
                  <td v-if="canEditTextAudit">
                    <div class="action-btns">
                      <button class="btn btn-sm btn-primary" @click="handleTextAuditRuleSave(row)">保存</button>
                      <button class="btn btn-sm" @click="cancelTextAuditRuleEdit">取消</button>
                    </div>
                  </td>
                </template>
                <template v-else>
                  <td><span :title="row.name">{{ row.name }}</span></td>
                  <td><span class="ext-keyword-cell" :title="row.content">{{ row.content || '—' }}</span></td>
                  <td>
                    <span :class="row.enabled ? 'tag tag-success' : 'tag tag-skip'">{{ row.enabled ? '启用' : '停用' }}</span>
                  </td>
                  <td v-if="canEditTextAudit">
                    <div class="action-btns">
                      <template v-if="row.inherited">
                        <button v-if="row.effective !== false" class="btn btn-sm" @click="handleTextAuditRuleOverride(row)">覆盖</button>
                      </template>
                      <template v-else>
                        <button class="btn btn-sm" @click="openTextAuditRuleEdit(row)">编辑</button>
                        <button v-if="row.reportType !== ''" class="btn btn-sm btn-danger-text" @click="handleTextAuditRuleRestore(row)">恢复继承</button>
                      </template>
                    </div>
                  </td>
                </template>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- ============ 禁用词库 ============ -->
        <div v-if="textAuditSubPanel === 'bannedWords'">
          <div v-if="canEditTextAudit" class="text-audit-banned-forms">
            <div class="text-audit-banned-add">
              <input v-model="newBannedWord.word" class="form-input" placeholder="禁用词" style="width: 140px;" @keydown.enter="handleAddBannedWord" />
              <input v-model="newBannedWord.content" class="form-input" placeholder="禁用理由" style="flex: 1;" @keydown.enter="handleAddBannedWord" />
              <select v-model="newBannedWord.defaultSeverity" class="form-select">
                <option v-for="s in TEXT_AUDIT_SEVERITIES" :key="s.value" :value="s.value">{{ s.label }}</option>
              </select>
              <button class="btn btn-sm btn-primary" :disabled="!newBannedWord.word.trim()" @click="handleAddBannedWord">＋ 添加</button>
            </div>
            <div class="text-audit-banned-import">
              <textarea
                v-model="bannedWordImportText"
                class="form-textarea"
                rows="3"
                placeholder="批量导入：粘贴禁用词，以换行/逗号/顿号/分号分隔（单次最多 200 个，重复自动跳过）"
              ></textarea>
              <button class="btn btn-sm" :disabled="!bannedWordImportText.trim()" @click="handleBannedWordBatchImport">📥 批量导入</button>
            </div>
          </div>
          <div class="table-container ext-table-container">
            <table class="ext-table">
              <thead>
                <tr>
                  <th style="width: 160px;">词条</th>
                  <th>禁用理由</th>
                  <th style="width: 90px;">级别</th>
                  <th style="width: 70px;">状态</th>
                  <th v-if="canEditTextAudit" style="width: 170px;">操作</th>
                </tr>
              </thead>
              <tbody>
                <tr v-if="textAuditBannedWords.length === 0">
                  <td :colspan="canEditTextAudit ? 5 : 4" style="text-align: center; color: var(--text-sub); padding: 24px;">暂无禁用词</td>
                </tr>
                <tr
                  v-for="row in textAuditBannedWords"
                  :key="row.id"
                  :class="{ 'text-audit-inherited': row.inherited, 'text-audit-overridden': row.inherited && row.effective === false }"
                >
                  <template v-if="textAuditEditingRuleId === row.id">
                    <td><span class="mono">{{ row.code }}</span></td>
                    <td><textarea v-model="textAuditRuleDraft.content" class="form-textarea" rows="2"></textarea></td>
                    <td>
                      <select v-model="textAuditRuleDraft.defaultSeverity" class="form-select">
                        <option v-for="s in TEXT_AUDIT_SEVERITIES" :key="s.value" :value="s.value">{{ s.label }}</option>
                      </select>
                    </td>
                    <td><label class="text-audit-enabled-check"><input type="checkbox" v-model="textAuditRuleDraft.enabled" /> 启用</label></td>
                    <td v-if="canEditTextAudit">
                      <div class="action-btns">
                        <button class="btn btn-sm btn-primary" @click="handleTextAuditRuleSave(row)">保存</button>
                        <button class="btn btn-sm" @click="cancelTextAuditRuleEdit">取消</button>
                      </div>
                    </td>
                  </template>
                  <template v-else>
                    <td>
                      <span class="mono">{{ row.name }}</span>
                      <div v-if="row.inherited" class="text-audit-scope-tag">{{ row.effective === false ? '已被覆盖' : '继承自全局' }}</div>
                    </td>
                    <td><span class="ext-keyword-cell" :title="row.content">{{ row.content || '—' }}</span></td>
                    <td>
                      <span class="tag" :class="'tag-' + row.defaultSeverity">{{ row.defaultSeverity === 'danger' ? '严重' : row.defaultSeverity === 'warning' ? '警告' : '提示' }}</span>
                    </td>
                    <td>
                      <span :class="row.enabled ? 'tag tag-success' : 'tag tag-skip'">{{ row.enabled ? '启用' : '停用' }}</span>
                    </td>
                    <td v-if="canEditTextAudit">
                      <div class="action-btns">
                        <template v-if="row.inherited">
                          <button v-if="row.effective !== false" class="btn btn-sm" @click="handleTextAuditRuleOverride(row)">覆盖</button>
                        </template>
                        <template v-else>
                          <button class="btn btn-sm" @click="openTextAuditRuleEdit(row)">编辑</button>
                          <button v-if="row.reportType !== ''" class="btn btn-sm btn-danger-text" @click="handleTextAuditRuleRestore(row)">删除</button>
                        </template>
                      </div>
                    </td>
                  </template>
                </tr>
              </tbody>
            </table>
          </div>
        </div>

        <!-- ============ 提示词与参数 ============ -->
        <div v-if="textAuditSubPanel === 'prompts'">
          <div class="text-audit-prompt-layout">
            <!-- 左：片段编辑器 -->
            <div class="text-audit-segments">
              <div v-if="textAuditSegments.length === 0" style="text-align: center; color: var(--text-sub); padding: 24px;">暂无提示词片段</div>
              <div
                v-for="seg in textAuditSegments"
                :key="seg.id"
                class="text-audit-segment"
                :class="{ 'text-audit-inherited': seg.reportType === '' && textAuditReportType !== '' }"
              >
                <div class="text-audit-segment-head">
                  <span class="text-audit-segment-title">
                    {{ TEXT_AUDIT_SEGMENT_LABELS[seg.segmentKey] || seg.segmentKey }}
                    <template v-if="seg.dimensionCode">（{{ TEXT_AUDIT_DIMENSION_LABELS[seg.dimensionCode] || seg.dimensionCode }}）</template>
                  </span>
                  <span v-if="seg.reportType !== ''" class="tag tag-primary">类型覆盖</span>
                  <span v-else-if="textAuditReportType !== ''" class="text-audit-scope-tag">{{ textAuditSegmentOverridden(seg) ? '已被覆盖' : '继承自全局' }}</span>
                  <span :class="seg.enabled ? 'tag tag-success' : 'tag tag-skip'">{{ seg.enabled ? '启用' : '停用' }}</span>
                </div>
                <div class="text-audit-placeholder-hint">{{ TEXT_AUDIT_SEGMENT_PLACEHOLDER_HINTS[seg.segmentKey] }}</div>
                <template v-if="textAuditEditingSegmentId === seg.id">
                  <textarea
                    v-model="textAuditSegmentDraft.templateText"
                    class="form-textarea"
                    rows="5"
                    :maxlength="TEXT_AUDIT_SEGMENT_MAX_CHARS"
                  ></textarea>
                  <div class="text-audit-char-count">{{ textAuditSegmentDraft.templateText.length }} / {{ TEXT_AUDIT_SEGMENT_MAX_CHARS }}</div>
                  <label class="text-audit-enabled-check"><input type="checkbox" v-model="textAuditSegmentDraft.enabled" /> 启用该片段</label>
                  <div class="action-btns">
                    <button class="btn btn-sm btn-primary" @click="handleTextAuditSegmentSave(seg)">保存</button>
                    <button class="btn btn-sm" @click="cancelTextAuditSegmentEdit">取消</button>
                  </div>
                </template>
                <template v-else>
                  <pre class="text-audit-segment-text">{{ seg.templateText }}</pre>
                  <div v-if="canEditTextAudit" class="action-btns">
                    <template v-if="seg.reportType === '' && textAuditReportType !== ''">
                      <button v-if="!textAuditSegmentOverridden(seg)" class="btn btn-sm" @click="handleTextAuditSegmentOverride(seg)">覆盖</button>
                    </template>
                    <template v-else>
                      <button class="btn btn-sm" @click="openTextAuditSegmentEdit(seg)">编辑</button>
                      <button v-if="seg.reportType !== ''" class="btn btn-sm btn-danger-text" @click="handleTextAuditSegmentRestore(seg)">恢复继承</button>
                    </template>
                  </div>
                </template>
              </div>
            </div>

            <!-- 右：Prompt 预览（仅反映已保存配置） -->
            <div class="text-audit-preview">
              <div class="text-audit-preview-head">
                <span class="card-title">Prompt 预览</span>
                <select v-model="textAuditPreviewSection" class="form-select" style="width: auto;">
                  <option v-for="(label, code) in TEXT_AUDIT_SECTION_LABELS" :key="code" :value="code">{{ code }} {{ label }}</option>
                </select>
              </div>
              <div class="text-audit-preview-note">仅反映已保存配置；章节标题/正文为示例占位</div>
              <div v-if="textAuditPreviewLoading" style="padding: 20px; text-align: center; color: var(--text-sub);">预览加载中...</div>
              <template v-else-if="textAuditPreview">
                <div class="text-audit-preview-rev">revision: {{ textAuditPreview.revision }}</div>
                <pre class="text-audit-preview-text">{{ textAuditPreview.prompt }}</pre>
              </template>
              <div v-else style="padding: 20px; text-align: center; color: var(--text-sub);">暂无预览</div>
            </div>
          </div>

          <!-- 执行参数 -->
          <div class="text-audit-exec-section">
            <div class="text-audit-exec-head">
              <span class="card-title">执行参数</span>
              <button v-if="canEditTextAudit" class="btn btn-sm btn-primary" :disabled="!textAuditExecAnyDirty" @click="handleTextAuditExecSave">保存修改</button>
            </div>
            <div class="table-container ext-table-container">
              <table class="ext-table">
                <thead>
                  <tr>
                    <th>参数</th>
                    <th style="width: 140px;">当前值</th>
                    <th style="width: 90px;">来源</th>
                    <th>说明</th>
                    <th v-if="canEditTextAudit && textAuditReportType !== ''" style="width: 110px;">操作</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="def in TEXT_AUDIT_EXEC_PARAM_DEFS" :key="def.key">
                    <td>
                      <span class="mono">{{ def.key }}</span>
                      <div class="text-audit-param-label">{{ def.label }}</div>
                    </td>
                    <td>
                      <input
                        v-model.number="textAuditExecDraft[def.key]"
                        type="number"
                        class="form-input text-audit-num-input"
                        :min="def.min"
                        :max="def.max ?? undefined"
                        :step="def.step"
                        :disabled="!canEditTextAudit"
                      />
                    </td>
                    <td>
                      <span
                        class="tag"
                        :class="textAuditExecEffective(def.key).source === 'type' ? 'tag-primary' : textAuditExecEffective(def.key).source === 'global' ? 'tag-success' : 'tag-skip'"
                      >{{ textAuditExecEffective(def.key).source === 'type' ? '类型覆盖' : textAuditExecEffective(def.key).source === 'global' ? '全局' : '内置默认' }}</span>
                    </td>
                    <td><span class="text-audit-param-hint">{{ def.hint }}</span></td>
                    <td v-if="canEditTextAudit && textAuditReportType !== ''">
                      <button
                        v-if="textAuditExecEffective(def.key).source === 'type'"
                        class="btn btn-sm btn-danger-text"
                        @click="handleTextAuditExecRestore(def.key)"
                      >恢复继承</button>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
          </div>
        </div>
      </template>
    </div>

    <!-- 文字审核 变更原因弹窗（所有写操作必填 reason，写入审计日志） -->
    <div v-if="showTextAuditReasonModal" class="modal-overlay active" @click.self="showTextAuditReasonModal = false">
      <div class="modal" style="width: 440px;">
        <div class="modal-header">📝 {{ textAuditReasonTitle || '填写变更原因' }}</div>
        <div class="modal-body">
          <div class="form-row">
            <label class="form-label">变更原因 <span class="required">*</span></label>
            <textarea
              v-model="textAuditReason"
              class="form-textarea"
              rows="3"
              placeholder="必填：说明本次修改原因，将写入审计日志"
            ></textarea>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showTextAuditReasonModal = false">取消</button>
          <button class="btn btn-primary" :disabled="!textAuditReason.trim() || textAuditSubmitting" @click="handleTextAuditReasonConfirm">
            {{ textAuditSubmitting ? '提交中...' : '确认提交' }}
          </button>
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

/* 文字审核模块样式 */
.text-audit-subbar {
  gap: 6px;
}

.text-audit-readonly-hint {
  font-size: 12px;
  color: var(--text-sub);
}

.text-audit-scope-hint {
  font-size: 12px;
  color: var(--primary);
}

.text-audit-scope-tag {
  font-size: 11px;
  color: var(--text-sub);
  margin-top: 2px;
}

.text-audit-inherited td {
  background: #F8FAFC;
  color: var(--text-sub);
}

.text-audit-overridden td {
  opacity: 0.6;
}

.text-audit-num-input {
  width: 90px;
}

.text-audit-enabled-check {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  white-space: nowrap;
}

.text-audit-banned-forms {
  padding: 4px 0 12px;
  border-bottom: 1px solid var(--border);
  margin-bottom: 12px;
}

.text-audit-banned-add {
  display: flex;
  gap: 8px;
  align-items: center;
  margin-bottom: 10px;
}

.text-audit-banned-import {
  display: flex;
  gap: 8px;
  align-items: flex-start;
}

.text-audit-banned-import textarea {
  flex: 1;
}

.text-audit-prompt-layout {
  display: flex;
  gap: 16px;
  align-items: flex-start;
}

.text-audit-segments {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 12px;
}

.text-audit-segment {
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px;
}

.text-audit-segment.text-audit-inherited {
  background: #F8FAFC;
}

.text-audit-segment-head {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}

.text-audit-segment-title {
  font-weight: 600;
  font-size: 13px;
}

.text-audit-placeholder-hint {
  font-size: 11px;
  color: var(--text-sub);
  margin-bottom: 6px;
}

.text-audit-segment-text {
  background: var(--bg-base);
  border-radius: 6px;
  padding: 8px 10px;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 160px;
  overflow-y: auto;
  margin: 0 0 8px;
  font-family: inherit;
}

.text-audit-char-count {
  font-size: 11px;
  color: var(--text-sub);
  text-align: right;
  margin-top: 4px;
}

.text-audit-preview {
  width: 420px;
  flex-shrink: 0;
  border: 1px solid var(--border);
  border-radius: 8px;
  padding: 12px;
  position: sticky;
  top: 0;
}

.text-audit-preview-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  margin-bottom: 6px;
}

.text-audit-preview-note {
  font-size: 11px;
  color: var(--text-sub);
  margin-bottom: 8px;
}

.text-audit-preview-rev {
  font-size: 11px;
  color: var(--text-sub);
  font-family: 'SF Mono', 'Menlo', monospace;
  margin-bottom: 6px;
}

.text-audit-preview-text {
  background: var(--bg-base);
  border-radius: 6px;
  padding: 10px;
  font-size: 12px;
  white-space: pre-wrap;
  word-break: break-all;
  max-height: 480px;
  overflow-y: auto;
  margin: 0;
  font-family: inherit;
}

.text-audit-exec-section {
  margin-top: 16px;
}

.text-audit-exec-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  margin-bottom: 8px;
}

.text-audit-param-label {
  font-size: 11px;
  color: var(--text-sub);
}

.text-audit-param-hint {
  font-size: 11px;
  color: var(--text-sub);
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
