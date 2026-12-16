/**
 * 审核工作台核心逻辑 composable
 * 从 AuditWorkbenchView.vue 中抽取的可复用逻辑
 */
import { ref, computed, onMounted, onUnmounted, nextTick, watch, inject } from 'vue'
import type { DocNode } from '@/api/report'
import { useRoute, useRouter } from 'vue-router'
import { useAuditStore } from '@/stores/audit'
import { useAppStore } from '@/stores/app'
import {
  submitReview,
  downloadReport,
  getCurrentAuditingReport,
  getReconciliationMatrix,
  getCrossPeriod,
  getUfaSummary,
  getUfaFields,
  getUfaReconciliations,
  type Issue,
  type UfaSummary,
  type UfaFieldValue,
  type UfaReconciliationResult,
} from '@/api/report'
import {
  clearIssueHighlights,
  findHighlightTarget,
  flashIssueTarget,
  focusIssueHighlight,
  focusReconLeftItem,
  scrollToHighlightTarget,
  type HighlightFocusReason,
  type HighlightFocusResult,
} from './highlight'
import { nextLeftItemIndex } from './reconLocate'
import type { UfaReconciliationLeftItem } from '@/api/report'
import { loadMockData } from './mockData'
import { mapWorkbenchIssueStatus } from './issueStatusMap'
import {
  LAST_OPENED_REPORT_KEY,
  MOCK_WORKBENCH_REPORT_ID,
} from './formatExtractLog'
import {
  buildAuditPanelModel,
  filterUfaReconciliations,
  isActionableStatus,
  isUfaExtractDiagnostic,
  mapLegacyCrossRowToCrossPanelRow,
  mapMatrixRowToComparisonPanelRow,
  mapUfaCrossResultToCrossPanelRow,
  resolvePanelResourceStatus,
  type ComparisonPanelRow,
  type CrossPanelRow,
  type PanelTabKey,
  type UfaFilter,
} from './auditPanelClassification'

export type RightTabKey = PanelTabKey

/** selectIssue 结果：正文加载失败与「章节缺失」是不同结论，不可混用文案 */
export type IssueSelectResult = Omit<HighlightFocusResult, 'reason'> & {
  reason?: HighlightFocusReason | 'content-load-failed'
}

/** 加载令牌校验器：false = 本次加载已被取代，迟到响应不得写入任何共享状态 */
type LoadGuard = () => boolean

function isStale(guard?: LoadGuard): boolean {
  return guard ? !guard() : false
}

/** store 加载器返回明确成败；失败时抛出，使 openWorkbenchReport 的 401/404/网络分支可达 */
function assertLoaded(outcome: { ok: boolean; error?: unknown } | void) {
  if (outcome && outcome.ok === false) throw outcome.error
}

/** 正文默认视觉倍率：工具栏显示 100% 时，实际渲染等同旧版 110% 缩放 */
export const CONTENT_BASE_ZOOM_PERCENT = 110

export function useAuditWorkbench() {
  const route = useRoute()
  const router = useRouter()
  const auditStore = useAuditStore()
  const appStore = useAppStore()
  const toast = inject('toast', null) as { warning?: (message: string) => void } | null
  let selectIssueSeq = 0
  let lastConsumedRouteIssueId = ''
  // 报告打开令牌（单调递增）：每次 openWorkbenchReport 取新令牌，仅最新一次打开可复位门闩并消费路由 issueId
  let reportOpenSeq = 0
  // 在途打开令牌（0 表示无进行中的打开）：被取代的旧打开不得改写它
  let inFlightReportOpenSeq = 0

  function isReportOpening(): boolean {
    return inFlightReportOpenSeq !== 0 && inFlightReportOpenSeq === reportOpenSeq
  }

  // ---- 本地 UI 状态 ----
  const contentRef = ref<HTMLElement | null>(null)
  const expandedNodes = ref<Set<string>>(new Set())

  function collectExpandableNodeIds(nodes: DocNode[]): string[] {
    const ids: string[] = []
    for (const node of nodes) {
      if (node.children?.length) {
        ids.push(node.id)
        ids.push(...collectExpandableNodeIds(node.children))
      }
    }
    return ids
  }

  function syncExpandedNodes(tree: DocNode[]) {
    expandedNodes.value = new Set(collectExpandableNodeIds(tree))
  }
  const activeRightTab = ref<RightTabKey>('issues')
  const zoomLevel = ref(100)
  const contentScale = computed(
    () => (zoomLevel.value / 100) * (CONTENT_BASE_ZOOM_PERCENT / 100),
  )
  const viewMode = ref<'original' | 'structured'>('original')
  const searchVisible = ref(false)
  const searchText = ref('')
  const searchMatches = ref<HTMLElement[]>([])
  const currentMatchIndex = ref(-1)
  const mockMode = ref(false)
  const loadError = ref('')
  const reportId = ref('')
  const isRecentReport = ref(false)
  const downloading = ref(false)
  const inboxWaitingCount = ref(0)

  // ---- 提交复核 ----
  const showSubmitModal = ref(false)
  const submitting = ref(false)

  // ---- 历史版本 ----
  const showVersionHistory = ref(false)
  const versionHistory = ref<any[]>([])

  // ---- 比对数据 ----
  const compareSources = ref([
    { id: 'sec3' as const, name: '§3 主要财务指标', checked: true },
    { id: 'bs' as const, name: '资产负债表', checked: true },
    { id: 'eq' as const, name: '净资产变动表', checked: true },
    { id: 'port' as const, name: '投资组合', checked: true },
  ])
  const compareResults = ref<ComparisonPanelRow[]>([])
  const crossPeriods = ref({ current: '本期', previous: '上期' })
  const crossResults = ref<CrossPanelRow[]>([])
  const crossNoPrevious = ref(false)
  const ufaSummary = ref<UfaSummary | null>(null)
  const ufaFields = ref<UfaFieldValue[]>([])
  const ufaCurrentResults = ref<UfaReconciliationResult[]>([])
  const ufaCrossResults = ref<UfaReconciliationResult[]>([])
  /** @deprecated Task7 前 View 兼容别名，等同 ufaCurrentResults */
  const ufaReconciliations = ufaCurrentResults

  const comparisonError = ref<string | null>(null)
  const currentError = ref<string | null>(null)
  const crossError = ref<string | null>(null)
  const comparisonLoading = ref(false)
  const currentLoading = ref(false)
  const crossLoading = ref(false)
  const currentFilter = ref<UfaFilter>('all')
  const crossFilter = ref<UfaFilter>('all')

  // ---- 计算属性 ----
  const groupedUfaFields = computed(() => {
    const groups: Record<string, UfaFieldValue[]> = {}
    for (const f of ufaFields.value) {
      const cat = f.category || '其他字段'
      if (!groups[cat]) {
        groups[cat] = []
      }
      groups[cat].push(f)
    }
    return groups
  })

  const auditPanelModel = computed(() =>
    buildAuditPanelModel({
      issues: auditStore.issues,
      comparisons: compareResults.value,
      current: ufaCurrentResults.value,
      cross: crossResults.value,
    }),
  )

  /** View 兼容：优先还原真实 Issue，合成失败项映射为最小 Issue 形状 */
  const filteredIssues = computed(() => {
    return auditPanelModel.value.issues.map((finding) => {
      const original = finding.original
      if (finding.issueId && original && typeof original === 'object' && 'reportId' in original) {
        return original as Issue
      }
      return {
        id: finding.id,
        reportId: reportId.value || '',
        severity: finding.severity,
        section: '',
        sectionTitle: '',
        title: finding.title,
        description: finding.description,
        ruleId: null,
        highlightPos: null,
        status: finding.status === '待处理' ? finding.status : '待处理',
        handler: null,
        handledAt: null,
        createdAt: null,
        diffValue: null,
        aiSuggestion: null,
        fundType: null,
        issueSource:
          finding.source === 'text'
            ? 'ai_audit'
            : finding.source === 'issues'
              ? null
              : 'data_validator',
        elementType: finding.source === 'text' ? 'text' : 'data',
        reconDetail: null,
        dataQuality: finding.dataQuality,
        stableKey: finding.stableKey,
      } as Issue & { dataQuality?: string; stableKey?: string }
    })
  })

  const textChecks = computed(() => {
    return auditPanelModel.value.text.map((i, idx) => ({
      id: i.id,
      displayId: `TC-${idx + 1}`,
      type: i.ruleId || '规则检出',
      content: i.title,
      section: i.sectionTitle || i.section,
      suggestion: i.aiSuggestion || i.description,
      level: i.severity,
      status: i.status,
      aiSuggestion: i.aiSuggestion,
      description: i.description,
      issueSource: i.issueSource,
      elementType: i.elementType,
    }))
  })

  const issueStats = computed(() => {
    const issues = auditPanelModel.value.issues
    return {
      danger: issues.filter((i) => i.severity === 'danger').length,
      warning: issues.filter((i) => i.severity === 'warning').length,
      info: issues.filter((i) => i.severity === 'info').length,
      skip: issues.filter((i) => i.status === '已忽略' || i.severity === 'skip').length,
    }
  })

  // 同步到审文机器人：快捷问「这份报告有什么问题」时与面板四维一致
  watch(
    issueStats,
    (stats) => {
      auditStore.setRobotPanelIssueStats({ ...stats })
    },
    { immediate: true },
  )

  onUnmounted(() => {
    reportOpenSeq += 1
    inFlightReportOpenSeq = 0
    auditStore.setRobotPanelIssueStats(null)
    selectIssueSeq += 1
    clearIssueHighlights(contentRef.value)
  })

  const reportTitle = computed(() => {
    if (auditStore.report?.fund) {
      return `${auditStore.report.fund.name} ${auditStore.report.reportType}`
    }
    return '华夏成长混合 2026Q1 季报'
  })

  const structuredData = computed(() => {
    const items: { field: string; value: string; source: string; mismatch: boolean }[] = []
    for (const row of compareResults.value) {
      items.push({
        field: row.field,
        value: row.reportValue,
        source: row.matchState === 'match' ? '各源一致' : row.matchState === 'tolerance' ? '容差内' : '存在差异',
        mismatch: row.matchState === 'mismatch',
      })
    }
    for (const issue of auditStore.issues) {
      if (issue.diffValue) {
        items.push({
          field: issue.title,
          value: issue.diffValue,
          source: `规则 ${issue.ruleId || '—'}`,
          mismatch: issue.severity === 'danger',
        })
      }
    }
    return items
  })

  const flatTree = computed(() => renderTree(auditStore.documentTree))

  const filteredUfaReconciliations = computed(() =>
    filterUfaReconciliations(ufaCurrentResults.value, currentFilter.value),
  )

  const filteredCrossResults = computed(() => {
    let items: CrossPanelRow[] = crossResults.value
    if (crossFilter.value !== 'all') {
      items = items.filter((row) => isActionableStatus(row.status))
    }
    // 过滤掉本期与上期值同时为空的记录（无实际比对内容，不展示）
    return items.filter((row) => {
      const curr = (row.currentValue ?? '').trim()
      const prev = (row.previousValue ?? '').trim()
      const isEmpty = (v: string) => v === '' || v === '—' || v === '-'
      return !(isEmpty(curr) && isEmpty(prev))
    })
  })

  /** View 兼容：旧模板期望 currentVal/previousVal/type/level */
  const filteredCrossResultsLegacy = computed(() =>
    filteredCrossResults.value.map((row) => ({
      ...row,
      currentVal: row.currentValue,
      previousVal: row.previousValue,
      type: row.ruleCode,
      level: row.severity,
    })),
  )

  /** View 兼容：旧模板期望 reportVal/valVal/taVal/posVal */
  const compareResultsLegacy = computed(() =>
    compareResults.value.map((row) => ({
      ...row,
      reportVal: row.reportValue,
      valVal: row.sourceValues.sec3,
      taVal: row.sourceValues.bs,
      posVal: row.sourceValues.port,
    })),
  )

  const compareTabState = computed(() =>
    resolvePanelResourceStatus({
      loading: comparisonLoading.value,
      error: comparisonError.value,
      total: compareResults.value.length,
      visible: compareResults.value.length,
    }),
  )
  const currentTabState = computed(() => {
    const listTotal = ufaCurrentResults.value.filter(
      (row) => !isUfaExtractDiagnostic(row.ruleCode),
    ).length
    return resolvePanelResourceStatus({
      loading: currentLoading.value,
      error: currentError.value,
      total: listTotal,
      visible: filteredUfaReconciliations.value.length,
    })
  })
  const crossTabState = computed(() => {
    if (crossNoPrevious.value && !crossLoading.value && !crossError.value && crossResults.value.length === 0) {
      return 'empty' as const
    }
    return resolvePanelResourceStatus({
      loading: crossLoading.value,
      error: crossError.value,
      total: crossResults.value.length,
      visible: filteredCrossResults.value.length,
    })
  })
  const issuesTabState = computed(() =>
    resolvePanelResourceStatus({
      loading: auditStore.loading,
      error: auditStore.issuesError ?? null,
      total: auditPanelModel.value.issues.length,
      visible: auditPanelModel.value.issues.length,
    }),
  )
  const textTabState = computed(() =>
    resolvePanelResourceStatus({
      loading: auditStore.loading,
      error: auditStore.issuesError ?? null,
      total: auditPanelModel.value.text.length,
      visible: auditPanelModel.value.text.length,
    }),
  )

  async function loadComparisonData(rid: string, guard?: LoadGuard) {
    comparisonLoading.value = true
    comparisonError.value = null
    try {
      const matrix = await getReconciliationMatrix(rid)
      if (isStale(guard)) return
      compareResults.value = matrix.map(mapMatrixRowToComparisonPanelRow)
    } catch (e: any) {
      if (isStale(guard)) return
      comparisonError.value = e?.message || '多源比对加载失败'
    } finally {
      if (!isStale(guard)) comparisonLoading.value = false
    }
  }

  async function loadCurrentReconciliations(rid: string, guard?: LoadGuard) {
    currentLoading.value = true
    currentError.value = null
    try {
      const ufaReconRes = await getUfaReconciliations(rid, 'current')
      if (isStale(guard)) return
      ufaCurrentResults.value = ufaReconRes.results
    } catch (e: any) {
      if (isStale(guard)) return
      currentError.value = e?.message || '当期比对加载失败'
    } finally {
      if (!isStale(guard)) currentLoading.value = false
    }
  }

  async function loadCrossReconciliations(rid: string, guard?: LoadGuard) {
    crossLoading.value = true
    crossError.value = null
    crossNoPrevious.value = false
    try {
      const [ufaCrossRes, legacyCross] = await Promise.all([
        getUfaReconciliations(rid, 'cross').catch((e: any) => {
          throw new Error(e?.message || 'UFA 跨期加载失败')
        }),
        getCrossPeriod(rid).catch((e: any) => {
          // 无上期报告属于空态，不是致命错误
          if (String(e?.message || e).includes('上期') || e?.response?.status === 404) {
            return { previousReportId: null as string | null, rows: [] as Awaited<ReturnType<typeof getCrossPeriod>>['rows'] }
          }
          throw e
        }),
      ])
      if (isStale(guard)) return
      ufaCrossResults.value = ufaCrossRes.results
      const ufaRows = ufaCrossRes.results.map(mapUfaCrossResultToCrossPanelRow)
      const legacyRows = legacyCross.rows.map(mapLegacyCrossRowToCrossPanelRow)
      crossResults.value = [...ufaRows, ...legacyRows]
      crossNoPrevious.value = !legacyCross.previousReportId && legacyRows.length === 0 && ufaRows.length === 0
    } catch (e: any) {
      if (isStale(guard)) return
      crossError.value = e?.message || '跨期比对加载失败'
    } finally {
      if (!isStale(guard)) crossLoading.value = false
    }
  }

  // ---- 数据加载 ----
  async function loadReconciliationData(rid: string, guard?: LoadGuard) {
    try {
      const summary = await getUfaSummary(rid)
      if (isStale(guard)) return
      ufaSummary.value = summary
    } catch {
      if (isStale(guard)) return
      ufaSummary.value = null
    }
    try {
      const ufaRes = await getUfaFields(rid)
      if (isStale(guard)) return
      ufaFields.value = ufaRes.fields
    } catch {
      if (isStale(guard)) return
      ufaFields.value = []
    }
    await Promise.allSettled([
      loadComparisonData(rid, guard),
      loadCurrentReconciliations(rid, guard),
      loadCrossReconciliations(rid, guard),
    ])
  }

  async function retryTab(tab: RightTabKey) {
    if (!reportId.value) return
    const openSeq = reportOpenSeq
    const guard = () => openSeq === reportOpenSeq
    if (tab === 'compare') await loadComparisonData(reportId.value, guard)
    else if (tab === 'current') await loadCurrentReconciliations(reportId.value, guard)
    else if (tab === 'cross') await loadCrossReconciliations(reportId.value, guard)
    else if (tab === 'issues' || tab === 'text') await auditStore.loadIssues(reportId.value)
  }

  async function loadFromBackend(rid: string, openSeq: number) {
    const guard = () => openSeq === reportOpenSeq
    assertLoaded(await auditStore.loadReport(rid))
    if (isStale(guard)) return
    syncExpandedNodes(auditStore.documentTree)
    const contentOutcome = await auditStore.loadContent(rid)
    if (isStale(guard)) return
    if (contentOutcome && contentOutcome.ok === false) {
      const status = (contentOutcome.error as any)?.response?.status
      if (status !== 409) assertLoaded(contentOutcome)
    }
    await auditStore.loadIssues(rid)
    if (isStale(guard)) return
    await loadReconciliationData(rid, guard)
  }

  // 文档树更新后（含审核完成 reload）自动展开全部父节点，避免目录项被折叠隐藏
  watch(
    () => auditStore.documentTree,
    (tree) => {
      if (tree.length > 0) {
        syncExpandedNodes(tree)
      }
    },
  )

  const auditOutcome = computed(() =>
    reportId.value ? auditStore.auditOutcomes?.[reportId.value] ?? null : null,
  )
  const auditRunning = computed(
    () =>
      reportId.value !== '' &&
      Boolean(auditStore.auditRunningByReport[reportId.value]) &&
      !auditOutcome.value,
  )
  const auditProgress = computed(() =>
    auditRunning.value ? (auditStore.auditProgressByReport?.[reportId.value] ?? auditStore.auditProgress) : 0,
  )
  const auditError = computed(() =>
    auditOutcome.value?.status === 'failed' ? auditOutcome.value.error : null,
  )

  watch(
    () => [reportId.value, auditOutcome.value] as const,
    async ([rid, outcome], [previousRid, previousOutcome]) => {
      if (
        rid === previousRid &&
        rid !== '' &&
        outcome?.status === 'completed' &&
        outcome !== previousOutcome
      ) {
        const openSeq = reportOpenSeq
        await loadReconciliationData(rid, () => openSeq === reportOpenSeq)
      }
    },
  )

  async function openWorkbenchReport(rid: string, opts?: { asRecent?: boolean }) {
    const openSeq = ++reportOpenSeq
    // 新报告打开即作废旧选择，并清掉上一份报告的正文/问题/勾稽结果，避免旧数据挂在新报告下
    selectIssueSeq += 1
    clearIssueHighlights(contentRef.value)
    reconLocate.value = null
    searchMatches.value = []
    currentMatchIndex.value = -1
    auditStore.selectedIssueId = null
    auditStore.selectedSectionId = null
    auditStore.contentHtml = ''
    auditStore.contentTotalSections = 0
    auditStore.contentTotalChars = 0
    // 只丢弃确属其它报告的问题：无 reportId 的合成项无法归属，交由本次 loadIssues 覆盖
    const foreignIssues = auditStore.issues.filter((issue) => issue.reportId && issue.reportId !== rid)
    if (foreignIssues.length > 0) {
      auditStore.issues = auditStore.issues.filter((issue) => !issue.reportId || issue.reportId === rid)
      auditStore.issuesTotal = auditStore.issues.length
    }
    compareResults.value = []
    crossResults.value = []
    crossNoPrevious.value = false
    ufaSummary.value = null
    ufaFields.value = []
    ufaCurrentResults.value = []
    ufaCrossResults.value = []
    comparisonLoading.value = false
    currentLoading.value = false
    crossLoading.value = false
    comparisonError.value = null
    currentError.value = null
    crossError.value = null
    reportId.value = rid
    inFlightReportOpenSeq = openSeq
    lastConsumedRouteIssueId = ''
    try {
      await loadFromBackend(rid, openSeq)
      // 已被更新的打开取代：不再改写状态、不消费路由 issueId
      if (openSeq !== reportOpenSeq) return
      mockMode.value = false
      loadError.value = ''
      isRecentReport.value = Boolean(opts?.asRecent)
      auditStore.setWorkbenchReportId(rid)
      localStorage.setItem(LAST_OPENED_REPORT_KEY, rid)
    } catch (e: any) {
      if (openSeq !== reportOpenSeq) return
      const status = e?.response?.status
      if (status === 401) {
        router.push('/login')
        return
      }
      if (status === 404) {
        localStorage.removeItem(LAST_OPENED_REPORT_KEY)
        isRecentReport.value = false
      }
      loadError.value = status ? `加载失败（HTTP ${status}）` : '加载失败（网络异常）'
      mockMode.value = true
      auditStore.setWorkbenchReportId(null)
      loadMockData(auditStore, reportId)
    } finally {
      // 只有令牌仍属当前打开时才复位在途门闩，避免旧打开把新打开的门闩翻回空闲
      if (inFlightReportOpenSeq === openSeq) inFlightReportOpenSeq = 0
    }
    await nextTick()
    if (openSeq !== reportOpenSeq) return
    consumeRouteIssueId()
  }

  function resolveRouteReportId(): string {
    return (
      (route.query.reportId as string) ||
      (route.params.reportId as string) ||
      ''
    )
  }

  // 消费路由中的 issueId（仅接受非空字符串；同一值不重复消费；清空时复位门闩）
  function consumeRouteIssueId() {
    const raw = route.query.issueId
    const issueId = typeof raw === 'string' ? raw.trim() : ''
    if (!issueId) {
      lastConsumedRouteIssueId = ''
      return
    }
    if (issueId === lastConsumedRouteIssueId) return
    lastConsumedRouteIssueId = issueId
    void selectIssue(issueId)
  }

  // ---- 生命周期 ----
  onMounted(async () => {
    let rid = resolveRouteReportId()
    let asRecent = false
    const openSeqAtMount = reportOpenSeq
    // Inbox 请求期间路由可能已指定报告（或已触发打开）：路由 > Inbox > localStorage 最近报告
    const routeTookOver = () => Boolean(resolveRouteReportId()) || reportOpenSeq !== openSeqAtMount
    if (!rid) {
      try {
        const current = await getCurrentAuditingReport()
        if (routeTookOver()) return
        rid = current.reportId || ''
        if (!rid && current.inProgressCount > 0) {
          inboxWaitingCount.value = current.inProgressCount
        }
      } catch {
        if (routeTookOver()) return
        rid = ''
      }
    }
    // 无审核中报告时，优先加载用户最近查看的报告（localStorage 持久化）
    if (!rid) {
      const lastOpenedId = localStorage.getItem(LAST_OPENED_REPORT_KEY)
      if (lastOpenedId && lastOpenedId !== MOCK_WORKBENCH_REPORT_ID) {
        rid = lastOpenedId
        asRecent = true
      }
    }
    if (!rid) {
      loadError.value = '暂无审核中的报告'
      mockMode.value = true
      auditStore.setWorkbenchReportId(null)
      loadMockData(auditStore, reportId)
      return
    }
    await openWorkbenchReport(rid, { asRecent })
  })

  // 同组件内切换报告（/audit?reportId=…）时重新加载，保持与路由一致
  watch(
    () => [route.query.reportId, route.params.reportId] as const,
    async ([queryId, paramId]) => {
      const rid = (queryId as string) || (paramId as string) || ''
      if (!rid || rid === reportId.value) return
      await openWorkbenchReport(rid)
    },
  )

  // 同一报告内 issueId 变化时消费；跨报告导航/报告加载期间的消费由 openWorkbenchReport 在新报告就绪后统一处理
  watch(
    () => route.query.issueId,
    () => {
      if (isReportOpening() || resolveRouteReportId() !== reportId.value) return
      consumeRouteIssueId()
    },
  )

  // ---- 交互处理 ----
  async function retryLoad() {
    if (!reportId.value) return
    loadError.value = ''
    await openWorkbenchReport(reportId.value, { asRecent: isRecentReport.value })
  }

  function selectNode(id: string) {
    auditStore.selectSection(id)

    // 自动展开该节点的所有祖先节点，使目录树中可见
    const expandAncestors = (nodes: any[], targetId: string, path: string[] = []): string[] | null => {
      for (const node of nodes) {
        if (node.id === targetId) return path
        if (node.children?.length) {
          const found = expandAncestors(node.children, targetId, [...path, node.id])
          if (found) return found
        }
      }
      return null
    }
    const ancestors = expandAncestors(auditStore.documentTree, id)
    if (ancestors) {
      const next = new Set(expandedNodes.value)
      for (const ancestorId of ancestors) {
        next.add(ancestorId)
      }
      expandedNodes.value = next
    }

    // 如果节点有子节点，切换展开/折叠
    const findNode = (nodes: any[], targetId: string): any | null => {
      for (const node of nodes) {
        if (node.id === targetId) return node
        if (node.children?.length) {
          const found = findNode(node.children, targetId)
          if (found) return found
        }
      }
      return null
    }
    const node = findNode(auditStore.documentTree, id)
    if (node?.children?.length) {
      toggleNode(id)
    }

    // 联动定位：在原文视图中查找对应 DOM 元素并滚动
    const scrollToSection = () => {
      const flashEl = (el: Element) => {
        el.scrollIntoView({ behavior: 'smooth', block: 'start' })
        el.classList.remove('highlight-flash')
        void (el as HTMLElement).offsetWidth
        el.classList.add('highlight-flash')
      }
      const tryScroll = (targetId: string): boolean => {
        const container = contentRef.value
        if (!container) return false
        for (const el of container.querySelectorAll('[data-node-id]')) {
          if (el.getAttribute('data-node-id') === targetId) {
            flashEl(el)
            return true
          }
        }
        return false
      }

      // 精确匹配优先
      if (tryScroll(id)) return

      // 降级：按文档树深度优先顺序找最近的存在锚点（不受展开状态影响）
      const collectIds = (nodes: any[], acc: string[] = []): string[] => {
        for (const n of nodes) {
          acc.push(n.id)
          if (n.children?.length) collectIds(n.children, acc)
        }
        return acc
      }
      const allIds = collectIds(auditStore.documentTree)
      const curIdx = allIds.indexOf(id)
      if (curIdx === -1) return
      for (let dist = 1; dist < allIds.length; dist++) {
        const prev = curIdx - dist >= 0 ? allIds[curIdx - dist] : null
        const next = curIdx + dist < allIds.length ? allIds[curIdx + dist] : null
        if (prev && tryScroll(prev)) return
        if (next && tryScroll(next)) return
      }
    }

    // 如果当前是原文视图且内容已渲染，直接滚动
    if (viewMode.value === 'original' && auditStore.contentHtml) {
      nextTick(() => scrollToSection())
    } else if (viewMode.value === 'original' && reportId.value) {
      // 内容未加载，先加载完整文档再滚动
      const openSeq = reportOpenSeq
      auditStore.loadContent(reportId.value).then(() => {
        if (openSeq !== reportOpenSeq) return
        nextTick(() => scrollToSection())
      })
    }
  }

  /** 纯 recon 问题（无表锚点、无原句、section 也不是文档锚点）在原文里无处可定位 */
  function isAnchorlessReconIssue(issue: Issue): boolean {
    const pos = issue.highlightPos
    const isRecon = pos?.type === 'recon' || Boolean(pos?.recon) || Boolean(issue.reconDetail)
    if (!isRecon || pos?.nodeId || pos?.quote) return false
    const section = (issue.section || '').trim()
    if (!section) return true
    if (findHighlightTarget(contentRef.value, section)) return false
    const inTree = (nodes: DocNode[]): boolean =>
      nodes.some((node) => node.id === section || inTree(node.children || []))
    return !inTree(auditStore.documentTree)
  }

  async function selectIssue(id: string): Promise<IssueSelectResult> {
    const seq = ++selectIssueSeq
    const openSeq = reportOpenSeq
    const isCurrent = () => seq === selectIssueSeq && openSeq === reportOpenSeq
    const superseded: IssueSelectResult = { ok: false, containerFocused: false, reason: 'superseded', target: null, marks: [] }
    clearIssueHighlights(contentRef.value)
    const issue = auditStore.issues.find(item => item.id === id)
    if (!issue) {
      if (!auditStore.issuesError) toast?.warning?.('未找到指定的问题，可能已删除或不属于当前报告')
      return { ok: false, containerFocused: false, reason: 'issue-not-found', target: null, marks: [] }
    }
    auditStore.selectIssue(id)
    if (isAnchorlessReconIssue(issue)) {
      return { ok: false, containerFocused: false, reason: 'no-anchor', target: null, marks: [] }
    }
    viewMode.value = 'original'
    if (!auditStore.contentHtml && reportId.value) {
      const outcome = await auditStore.loadContent(reportId.value)
      if (!isCurrent()) return superseded
      if (outcome && outcome.ok === false) {
        toast?.warning?.('正文加载失败，无法定位原文')
        return { ok: false, containerFocused: false, reason: 'content-load-failed', target: null, marks: [] }
      }
    }
    await nextTick()
    if (!isCurrent()) return superseded
    let result = focusIssueHighlight(contentRef.value, issue, issue.section)
    if (!result.containerFocused) {
      await new Promise(resolve => window.setTimeout(resolve, 120))
      await nextTick()
      if (!isCurrent()) return superseded
      result = focusIssueHighlight(contentRef.value, issue, issue.section)
    }
    if (result.reason === 'quote-not-found') toast?.warning?.('未精确定位到原句，已定位至所属章节')
    if (result.reason === 'no-anchor') toast?.warning?.('未在原文中找到该问题所属章节')
    return result
  }

  // ---- 钩稽项 → 原文定位 ----
  const reconLocate = ref<{ key: string; items: UfaReconciliationLeftItem[]; index: number } | null>(null)

  async function locateLeftItem(item: UfaReconciliationLeftItem, toastFn?: any) {
    const openSeq = reportOpenSeq
    const isCurrent = () => openSeq === reportOpenSeq
    if (viewMode.value !== 'original') {
      viewMode.value = 'original'
    }
    if (!auditStore.contentHtml && reportId.value) {
      await auditStore.loadContent(reportId.value)
      if (!isCurrent()) return
    }
    await nextTick()
    if (!isCurrent()) return
    let ok = focusReconLeftItem(contentRef.value, item)
    if (!ok) {
      // 内容 DOM 可能尚未渲染完成，再试一次（对齐 selectIssue 的重试模式）
      await new Promise((resolve) => window.setTimeout(resolve, 120))
      await nextTick()
      if (!isCurrent()) return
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

  function selectCrossResult(row: any, toastFn?: any) {
    if (row?.source === 'ufa-cross' && Array.isArray(row?.leftItems) && row.leftItems.length > 0) {
      void selectReconRow(row.stableKey || row.ruleCode, row.leftItems, toastFn)
      return
    }
    // ……原有函数体保持不变……
    if (!contentRef.value) return
    if (viewMode.value !== 'original') {
      viewMode.value = 'original'
    }
    nextTick(() => {
      if (!contentRef.value) return
      let searchText = ''
      const currentVal = row.currentVal ?? row.currentValue
      if (currentVal && currentVal !== '—') {
        searchText = String(currentVal).trim()
      } else if (row.field) {
        searchText = String(row.field).trim()
      }
      
      if (!searchText) return

      const allNodes = contentRef.value.querySelectorAll('[data-node-id]')
      let targetNode: Element | null = null

      for (const node of allNodes) {
        const text = node.textContent || ''
        if (text.includes(searchText)) {
          targetNode = node
          break
        }
      }

      if (targetNode) {
        const targetId = targetNode.getAttribute('data-node-id')
        if (targetId) {
          auditStore.selectSection(targetId)
          // Expand ancestors manually without calling selectNode which might scroll again
          const expandAncestors = (nodes: any[], tId: string, path: string[] = []): string[] | null => {
            for (const node of nodes) {
              if (node.id === tId) return path
              if (node.children?.length) {
                const found = expandAncestors(node.children, tId, [...path, node.id])
                if (found) return found
              }
            }
            return null
          }
          const ancestors = expandAncestors(auditStore.documentTree, targetId)
          if (ancestors) {
            const next = new Set(expandedNodes.value)
            for (const ancestorId of ancestors) {
              next.add(ancestorId)
            }
            expandedNodes.value = next
          }
        }
        scrollToHighlightTarget(contentRef.value, targetNode)
        flashIssueTarget(targetNode)
      }
    })
  }

  function handleContentClick(e: MouseEvent) {
    if (!(e.target instanceof Element)) return
    const target = e.target
    const issueIds = target.getAttribute('data-issue-ids') || target.closest('[data-issue-ids]')?.getAttribute('data-issue-ids')
    if (issueIds) {
      const firstIssueId = issueIds.split(',')[0]
      auditStore.selectIssue(firstIssueId)
      activeRightTab.value = 'issues'
      nextTick(() => {
        let card: Element | null = null
        for (const el of document.querySelectorAll('.issue-card[data-issue-id]')) {
          if (el.getAttribute('data-issue-id') === firstIssueId) {
            card = el
            break
          }
        }
        if (card) {
          card.scrollIntoView({ behavior: 'smooth', block: 'center' })
          card.classList.add('issue-flash')
          setTimeout(() => card?.classList.remove('issue-flash'), 3000)
        }
      })
    }
  }

  async function handleIssueAction(issueId: string, status: string) {
    await auditStore.handleIssue(issueId, mapWorkbenchIssueStatus(status))
  }

  async function startAudit() {
    if (reportId.value) {
      await auditStore.startAudit(reportId.value)
    }
  }

  function toggleNode(id: string) {
    const next = new Set(expandedNodes.value)
    if (next.has(id)) {
      next.delete(id)
    } else {
      next.add(id)
    }
    expandedNodes.value = next
  }

  function renderTree(nodes: any[], level: number = 0): any[] {
    const result: any[] = []
    for (const node of nodes) {
      const hasChildren = node.children && node.children.length > 0
      const isExpanded = expandedNodes.value.has(node.id)
      const isActive = auditStore.selectedSectionId === node.id
      const issueCount = auditStore.issues.filter((i) => i.section === node.id).length
      result.push({ ...node, hasChildren, isExpanded, isActive, issueCount, level, pageNumber: node.pageNumber || node.page_number })
      if (hasChildren && isExpanded) {
        result.push(...renderTree(node.children, level + 1))
      }
    }
    return result
  }

  function severityLabel(s: string) {
    return s === 'danger' ? '严重' : s === 'warning' ? '警告' : s === 'info' ? '提示' : '跳过'
  }

  // 缩放
  function zoomIn() { zoomLevel.value = Math.min(150, zoomLevel.value + 10) }
  function zoomOut() { zoomLevel.value = Math.max(50, zoomLevel.value - 10) }
  function zoomReset() { zoomLevel.value = 100 }

  // 全文搜索
  function performSearch() {
    if (!contentRef.value || !searchText.value.trim()) {
      searchMatches.value = []
      currentMatchIndex.value = -1
      return
    }
    contentRef.value.querySelectorAll('.search-highlight').forEach(el => {
      const parent = el.parentNode
      if (parent) parent.replaceChild(document.createTextNode(el.textContent || ''), el)
      parent?.normalize()
    })
    const text = searchText.value.trim()
    const walker = document.createTreeWalker(contentRef.value, NodeFilter.SHOW_TEXT)
    const textNodes: Text[] = []
    while (walker.nextNode()) textNodes.push(walker.currentNode as Text)

    searchMatches.value = []
    for (let ni = 0; ni < textNodes.length; ni++) {
      let node = textNodes[ni]
      const content = node.textContent || ''
      let idx = content.toLowerCase().indexOf(text.toLowerCase())
      while (idx !== -1) {
        const range = document.createRange()
        range.setStart(node, idx)
        range.setEnd(node, idx + text.length)
        const mark = document.createElement('mark')
        mark.className = 'search-highlight'
        range.surroundContents(mark)
        searchMatches.value.push(mark)
        const afterText = mark.nextSibling as Text
        if (afterText) {
          idx = afterText.textContent?.toLowerCase().indexOf(text.toLowerCase()) ?? -1
          if (idx !== -1) { node = afterText } else break
        } else break
      }
    }
    if (searchMatches.value.length > 0) {
      currentMatchIndex.value = 0
      scrollToMatch(0)
    }
  }

  function scrollToMatch(index: number) {
    if (index < 0 || index >= searchMatches.value.length) return
    searchMatches.value.forEach(m => m.classList.remove('search-highlight-active'))
    const el = searchMatches.value[index]
    el.classList.add('search-highlight-active')
    el.scrollIntoView({ behavior: 'smooth', block: 'center' })
  }

  function searchNext() {
    if (searchMatches.value.length === 0) return
    currentMatchIndex.value = (currentMatchIndex.value + 1) % searchMatches.value.length
    scrollToMatch(currentMatchIndex.value)
  }

  function searchPrev() {
    if (searchMatches.value.length === 0) return
    currentMatchIndex.value = (currentMatchIndex.value - 1 + searchMatches.value.length) % searchMatches.value.length
    scrollToMatch(currentMatchIndex.value)
  }

  // 下载
  async function handleDownload(toastFn: any) {
    if (!reportId.value) return
    downloading.value = true
    try {
      const blob = await downloadReport(reportId.value)
      const url = URL.createObjectURL(blob)
      const a = document.createElement('a')
      a.href = url
      a.download = `${reportTitle.value}_审核报告.pdf`
      a.click()
      URL.revokeObjectURL(url)
      toastFn?.success?.('下载已开始')
    } catch {
      toastFn?.error?.('下载失败，请稍后重试')
    } finally {
      downloading.value = false
    }
  }

  // 历史版本
  function openVersionHistory() {
    if (!auditStore.report) return
    showVersionHistory.value = true
    versionHistory.value = [
      { version: auditStore.report.version || '初稿', date: auditStore.report.createdAt || '—', status: auditStore.report.status, current: true },
      { version: '初稿', date: '2026-04-20', status: '已替换', current: false },
    ]
    if (auditStore.report.version === '终稿') {
      versionHistory.value.splice(1, 0, { version: '修改稿', date: '2026-04-25', status: '已替换', current: false })
    }
  }

  // 提交复核
  async function handleSubmitReview(data: { reviewer: string; conclusion: string; comment: string }, toastFn: any) {
    if (!reportId.value) return
    submitting.value = true
    try {
      await submitReview(reportId.value, {
        reviewer: data.reviewer,
        conclusion: data.conclusion,
        comment: data.comment || undefined,
      })
      showSubmitModal.value = false

      const next = await getCurrentAuditingReport()
      if (next.reportId && next.reportId !== reportId.value) {
        await router.push({ path: '/audit', query: { reportId: next.reportId } })
        toastFn?.success?.('提交复核成功，已打开下一份')
      } else {
        const extra = next.inProgressCount > 0 ? `还有 ${next.inProgressCount} 份在审核中` : 'Inbox 已空'
        toastFn?.success?.(`提交复核成功。${extra}`)
      }
    } catch {
      toastFn?.error?.('提交复核失败')
    } finally {
      submitting.value = false
    }
  }

  return {
    // 状态
    contentRef, expandedNodes, activeRightTab, zoomLevel, contentScale, viewMode,
    searchVisible, searchText, searchMatches, currentMatchIndex,
    mockMode, loadError, reportId, downloading, isRecentReport,
    showSubmitModal, submitting, showVersionHistory, versionHistory,
    inboxWaitingCount,
    reconLocate,
    compareSources,
    compareResults: compareResultsLegacy,
    compareResultsNormalized: compareResults,
    crossPeriods,
    crossResults: filteredCrossResultsLegacy,
    crossResultsNormalized: crossResults,
    crossFilter,
    filteredCrossResults: filteredCrossResultsLegacy,
    currentFilter,
    filteredUfaReconciliations,
    textChecks,
    ufaSummary,
    ufaFields,
    ufaReconciliations,
    ufaCurrentResults,
    ufaCrossResults,
    comparisonError,
    currentError,
    crossError,
    comparisonLoading,
    currentLoading,
    crossLoading,
    crossNoPrevious,
    // 计算属性
    auditRunning,
    auditProgress,
    auditError,
    auditPanelModel,
    compareTabState,
    currentTabState,
    crossTabState,
    issuesTabState,
    textTabState,
    issueStats, reportTitle, structuredData, flatTree, groupedUfaFields, filteredIssues,
    // 方法
    retryLoad, retryTab, selectNode, selectIssue, selectCrossResult, selectReconRow, cycleReconLeftItem, handleContentClick,
    handleIssueAction, startAudit, toggleNode, severityLabel,
    zoomIn, zoomOut, zoomReset,
    performSearch, searchNext, searchPrev,
    handleDownload, openVersionHistory, handleSubmitReview,
    // Store
    auditStore, appStore,
  }
}
