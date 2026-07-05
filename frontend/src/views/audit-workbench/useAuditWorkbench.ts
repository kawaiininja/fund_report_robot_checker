/**
 * 审核工作台核心逻辑 composable
 * 从 AuditWorkbenchView.vue 中抽取的可复用逻辑
 */
import { ref, computed, onMounted, nextTick, watch } from 'vue'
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
  type UfaSummary,
} from '@/api/report'
import { flashIssueTarget, focusIssueHighlight, getIssueHighlightPos, scrollToHighlightTarget } from './highlight'
import { loadMockData } from './mockData'

export type RightTabKey = 'issues' | 'compare' | 'cross' | 'text'

/** 正文默认视觉倍率：工具栏显示 100% 时，实际渲染等同旧版 110% 缩放 */
export const CONTENT_BASE_ZOOM_PERCENT = 110

export function useAuditWorkbench() {
  const route = useRoute()
  const router = useRouter()
  const auditStore = useAuditStore()
  const appStore = useAppStore()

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
  const downloading = ref(false)

  // ---- 提交复核 ----
  const showSubmitModal = ref(false)
  const submitting = ref(false)

  // ---- 历史版本 ----
  const showVersionHistory = ref(false)
  const versionHistory = ref<any[]>([])

  // ---- 比对数据 ----
  const compareSources = ref([
    { id: 'sec3', name: '§3 主要财务指标', checked: true },
    { id: 'bs', name: '资产负债表', checked: true },
    { id: 'eq', name: '净资产变动表', checked: true },
    { id: 'port', name: '投资组合', checked: true },
  ])
  const compareResults = ref<
    { field: string; reportVal: string; valVal: string; taVal: string; posVal: string; matchState: 'match' | 'tolerance' | 'mismatch' }[]
  >([])
  const crossPeriods = ref({ current: '本期', previous: '上期' })
  const crossResults = ref<
    { field: string; currentVal: string; previousVal: string; type: string; level: 'danger' | 'warning' | 'info'; status: string }[]
  >([])
  const ufaSummary = ref<UfaSummary | null>(null)
  const textChecks = ref<
    { id: string; type: string; content: string; section: string; suggestion: string; level: string }[]
  >([])

  // ---- 计算属性 ----
  const issueStats = computed(() => {
    const issues = auditStore.issues
    return {
      danger: issues.filter((i) => i.severity === 'danger').length,
      warning: issues.filter((i) => i.severity === 'warning').length,
      info: issues.filter((i) => i.severity === 'info').length,
      skip: issues.filter((i) => i.status === '已忽略').length,
    }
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
        value: row.reportVal,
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

  // ---- 数据加载 ----
  async function loadReconciliationData(rid: string) {
    try {
      ufaSummary.value = await getUfaSummary(rid)
    } catch {
      ufaSummary.value = null
    }
    try {
      const matrix = await getReconciliationMatrix(rid)
      compareResults.value = matrix.map((row) => ({
        field: `${row.field} (${row.ruleCode})`,
        reportVal: row.left?.value != null ? String(row.left.value) : '—',
        valVal: row.right?.source === '§3' ? String(row.right.value ?? '—') : '—',
        taVal: row.right?.source === 'balance_sheet' ? String(row.right.value ?? '—') : '—',
        posVal: row.delta != null ? String(row.delta) : '—',
        matchState: row.status === 'pass' ? 'match' as const : row.status === 'fail' ? 'mismatch' as const : 'tolerance' as const,
      }))
    } catch { /* 无数据时保留空表 */ }
    try {
      const cross = await getCrossPeriod(rid)
      crossResults.value = cross.rows.map((row) => ({
        field: row.field,
        currentVal: row.currentValue != null ? String(row.currentValue) : '—',
        previousVal: row.previousValue != null ? String(row.previousValue) : '—',
        type: row.ruleCode,
        level: row.level as 'danger' | 'warning' | 'info',
        status: row.status,
      }))
    } catch { /* 无上期报告 */ }
    textChecks.value = auditStore.issues
      .filter((i) => i.severity === 'info' || (i.title && /文字|披露|模板|用词/.test(i.title)))
      .map((i, idx) => ({
        id: `TC-${idx + 1}`,
        type: i.ruleId || '规则检出',
        content: i.title,
        section: i.sectionTitle || i.section,
        suggestion: i.aiSuggestion || i.description,
        level: i.severity,
      }))
  }

  async function loadFromBackend(rid: string) {
    await auditStore.loadReport(rid)
    syncExpandedNodes(auditStore.documentTree)
    await auditStore.loadContent(rid)
    await auditStore.loadIssues(rid)
    await loadReconciliationData(rid)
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

  watch(
    () => auditStore.auditRunning,
    async (running, wasRunning) => {
      if (wasRunning && !running && reportId.value && !auditStore.error) {
        await loadReconciliationData(reportId.value)
      }
    },
  )

  // ---- 生命周期 ----
  onMounted(async () => {
    let rid = (route.query.reportId as string) || (route.params.reportId as string) || ''
    if (!rid) {
      try {
        const current = await getCurrentAuditingReport()
        rid = current.reportId || ''
      } catch { rid = '' }
    }
    if (!rid) {
      loadError.value = '暂无审核中的报告'
      mockMode.value = true
      loadMockData(auditStore, reportId)
      return
    }
    reportId.value = rid
    try {
      await loadFromBackend(rid)
      mockMode.value = false
      loadError.value = ''
    } catch (e: any) {
      const status = e?.response?.status
      if (status === 401) { router.push('/login'); return }
      loadError.value = status ? `加载失败（HTTP ${status}）` : '加载失败（网络异常）'
      mockMode.value = true
      loadMockData(auditStore, reportId)
    }
  })

  // ---- 交互处理 ----
  async function retryLoad() {
    if (!reportId.value) return
    loadError.value = ''
    try {
      await loadFromBackend(reportId.value)
      mockMode.value = false
    } catch (e: any) {
      const status = e?.response?.status
      if (status === 401) { router.push('/login'); return }
      loadError.value = status ? `加载失败（HTTP ${status}）` : '加载失败（网络异常）'
      mockMode.value = true
    }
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
        const el = contentRef.value?.querySelector(`[data-node-id="${targetId}"]`)
        if (el) {
          flashEl(el)
          return true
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
      auditStore.loadContent(reportId.value).then(() => {
        nextTick(() => scrollToSection())
      })
    }
  }

  async function selectIssue(id: string) {
    auditStore.selectIssue(id)
    const issue = auditStore.issues.find((i) => i.id === id)
    const highlightPos = getIssueHighlightPos(issue)

    // highlightPos.nodeId 为空时 fallback 到 issue.section 作为定位锚点
    const targetNodeId = highlightPos?.nodeId || issue?.section || ''
    if (!targetNodeId) return

    if (highlightPos?.type === 'table') {
      viewMode.value = 'original'
    }

    if (!auditStore.contentHtml && reportId.value) {
      await auditStore.loadContent(reportId.value)
    }

    await nextTick()

    if (focusIssueHighlight(contentRef.value, issue, targetNodeId)) {
      return
    }

    // 内容 DOM 可能尚未渲染完成，再试一次
    window.setTimeout(() => {
      focusIssueHighlight(contentRef.value, issue, targetNodeId)
    }, 120)
  }

  function selectCrossResult(row: any) {
    if (!contentRef.value) return
    if (viewMode.value !== 'original') {
      viewMode.value = 'original'
    }
    nextTick(() => {
      if (!contentRef.value) return
      let searchText = ''
      if (row.currentVal && row.currentVal !== '—') {
        searchText = String(row.currentVal).trim()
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
    const target = e.target as HTMLElement
    const issueIds = target.getAttribute('data-issue-ids') || target.closest('[data-issue-ids]')?.getAttribute('data-issue-ids')
    if (issueIds) {
      const firstIssueId = issueIds.split(',')[0]
      auditStore.selectIssue(firstIssueId)
      activeRightTab.value = 'issues'
      nextTick(() => {
        const card = document.querySelector(`.issue-card[data-issue-id="${firstIssueId}"]`)
        if (card) {
          card.scrollIntoView({ behavior: 'smooth', block: 'center' })
          card.classList.add('issue-flash')
          setTimeout(() => card.classList.remove('issue-flash'), 3000)
        }
      })
    }
  }

  async function handleIssueAction(issueId: string, status: string) {
    await auditStore.handleIssue(issueId, status)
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
      toastFn?.success?.('提交复核成功')
      showSubmitModal.value = false
    } catch {
      toastFn?.error?.('提交复核失败')
    } finally {
      submitting.value = false
    }
  }

  const crossFilter = ref<'all' | 'mismatch'>('all')

  const filteredCrossResults = computed(() => {
    if (crossFilter.value === 'all') return crossResults.value
    return crossResults.value.filter((r) => r.status === 'fail' || r.level === 'danger' || r.level === 'warning')
  })

  return {
    // 状态
    contentRef, expandedNodes, activeRightTab, zoomLevel, contentScale, viewMode,
    searchVisible, searchText, searchMatches, currentMatchIndex,
    mockMode, loadError, reportId, downloading,
    showSubmitModal, submitting, showVersionHistory, versionHistory,
    compareSources, compareResults, crossPeriods, crossResults, 
    crossFilter, filteredCrossResults, textChecks, ufaSummary,
    // 计算属性
    issueStats, reportTitle, structuredData, flatTree,
    // 方法
    retryLoad, selectNode, selectIssue, selectCrossResult, handleContentClick,
    handleIssueAction, startAudit, toggleNode, severityLabel,
    zoomIn, zoomOut, zoomReset,
    performSearch, searchNext, searchPrev,
    handleDownload, openVersionHistory, handleSubmitReview,
    // Store
    auditStore, appStore,
  }
}
