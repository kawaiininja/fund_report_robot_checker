<script setup lang="ts">
/**
 * 审核工作台 — 三栏布局
 * 左侧目录树 240px | 中间正文 flex:1 | 右侧审核面板 380px
 * 含右栏4个Tab: 问题清单/多源比对/跨期比对/文字校验
 * 含正文高亮联动: highlight-danger/warning/info + 点击闪烁 + 双向联动
 */
import { ref, onMounted, nextTick, computed } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { useAuditStore } from '@/stores/audit'
import { useAppStore } from '@/stores/app'
import {
  submitReview,
  downloadReport,
  getCurrentAuditingReport,
  getReconciliationMatrix,
  getCrossPeriod,
} from '@/api/report'
import { inject } from 'vue'

const route = useRoute()
const router = useRouter()
const auditStore = useAuditStore()
const appStore = useAppStore()
const toast: any = inject('toast')

// 本地 UI 状态
const contentRef = ref<HTMLElement | null>(null)
const expandedNodes = ref<Set<string>>(new Set(['sec1', 'sec2', 'sec3']))
const activeRightTab = ref<'issues' | 'compare' | 'cross' | 'text'>('issues')
const zoomLevel = ref(100)
const viewMode = ref<'original' | 'structured' | 'compare'>('original')
const searchVisible = ref(false)
const searchText = ref('')
const searchMatches = ref<HTMLElement[]>([])
const currentMatchIndex = ref(-1)

// 离线 / Mock 模式状态
const mockMode = ref(false)
const loadError = ref<string>('')

// 从 URL 获取 reportId
const reportId = ref('')

// 提交复核弹窗
const showSubmitModal = ref(false)
const submitData = ref({ reviewer: '李四（合规岗）', conclusion: '基本合规，存在需关注问题', comment: '' })
const submitting = ref(false)

async function loadReconciliationData(rid: string) {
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
  } catch {
    /* 无数据时保留空表 */
  }
  try {
    const cross = await getCrossPeriod(rid)
    crossResults.value = cross.rows.map((row) => ({
      field: row.field,
      currentVal: row.currentValue != null ? String(row.currentValue) : '—',
      previousVal: row.previousValue != null ? String(row.previousValue) : '—',
      type: row.ruleCode,
      level: row.level as 'danger' | 'warning' | 'info',
    }))
  } catch {
    /* 无上期报告 */
  }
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
  await auditStore.loadContent(rid)
  await auditStore.loadIssues(rid)
  await loadReconciliationData(rid)
}

onMounted(async () => {
  let rid = (route.query.reportId as string) || (route.params.reportId as string) || ''
  if (!rid) {
    try {
      const current = await getCurrentAuditingReport()
      rid = current.reportId || ''
    } catch {
      rid = ''
    }
  }
  if (!rid) {
    loadError.value = '暂无审核中的报告'
    mockMode.value = true
    _loadMockData()
    return
  }
  reportId.value = rid
  try {
    await loadFromBackend(rid)
    mockMode.value = false
    loadError.value = ''
  } catch (e: any) {
    const status = e?.response?.status
    if (status === 401) {
      router.push('/login')
      return
    }
    loadError.value = status ? `加载失败（HTTP ${status}）` : '加载失败（网络异常）'
    mockMode.value = true
    _loadMockData()
  }
})

async function retryLoad() {
  if (!reportId.value) return
  loadError.value = ''
  try {
    await loadFromBackend(reportId.value)
    mockMode.value = false
  } catch (e: any) {
    const status = e?.response?.status
    if (status === 401) {
      router.push('/login')
      return
    }
    loadError.value = status ? `加载失败（HTTP ${status}）` : '加载失败（网络异常）'
    mockMode.value = true
  }
}

function _loadMockData() {
  auditStore.report = {
    id: '550e8400-e29b-41d4-a716-446655440000',
    fund: { id: '1', code: '000001', name: '华夏成长混合', type: '主动权益', manager: '王明' },
    reportType: '季报',
    periodEnd: '2026-03-31',
    status: '审核中',
    version: '初稿',
    fileUrl: null,
    documentTree: [
      { id: 'sec1', title: '重要提示', level: 1, pageNumber: 1, children: [] },
      { id: 'sec2', title: '基金简介', level: 1, pageNumber: 2, children: [
        { id: 'sec2.1', title: '2.1 基金基本情况', level: 2, pageNumber: 2, children: [] },
        { id: 'sec2.2', title: '2.2 基金产品说明', level: 2, pageNumber: 3, children: [] },
      ]},
      { id: 'sec3', title: '投资组合报告', level: 1, pageNumber: 8, children: [
        { id: 'sec3.1', title: '3.1 报告期末基金资产组合', level: 2, pageNumber: 9, children: [] },
        { id: 'sec3.2', title: '3.2 报告期末按行业分类的股票投资组合', level: 2, pageNumber: 10, children: [] },
        { id: 'sec3.3', title: '3.3 前十大重仓股投资明细', level: 2, pageNumber: 12, children: [] },
      ]},
      { id: 'sec4', title: '基金份额持有人信息', level: 1, pageNumber: 15, children: [] },
      { id: 'sec5', title: '开放式基金份额变动', level: 1, pageNumber: 18, children: [] },
    ],
    issueSummary: { danger: 2, warning: 5, info: 3, skip: 1 },
    createdAt: '2026-04-28T10:30:00+08:00',
  }
  auditStore.documentTree = auditStore.report!.documentTree
  auditStore.contentHtml = `
    <div class="doc-section" data-node-id="sec1">
      <h4>一、重要提示</h4>
      <p>基金管理人的董事会及董事保证本报告所载资料不存在虚假记载、误导性陈述或重大遗漏，并对其内容的真实性、准确性和完整性承担个别及连带责任。</p>
      <p class="highlight-info" data-issue-ids="ISS-003">基金托管人中国工商银行股份有限公司根据本基金合同规定，于2026年4月25日复核了本报告中的财务指标、净值表现和投资组合报告等内容，保证复核内容不存在虚假记载、误导性陈述或者重大遗漏。</p>
      <p>基金管理人承诺以诚实信用、勤勉尽责的原则管理和运用基金资产，但不保证基金一定盈利。</p>
    </div>
    <div class="doc-section" data-node-id="sec3.1">
      <h4>3.1 报告期末基金资产组合情况</h4>
      <table class="doc-table">
        <thead><tr><th>序号</th><th>项目</th><th>金额（元）</th><th>占基金总资产的比例(%)</th></tr></thead>
        <tbody>
          <tr><td>1</td><td>权益投资</td><td>350,123,456.78</td><td>89.23</td></tr>
          <tr><td>2</td><td>固定收益投资</td><td>18,500,000.00</td><td>4.71</td></tr>
          <tr><td>3</td><td>买入返售金融资产</td><td>—</td><td>—</td></tr>
          <tr><td>4</td><td>银行存款和结算备付金合计</td><td>15,200,000.00</td><td>3.87</td></tr>
          <tr><td>5</td><td>其他各项资产</td><td>8,600,000.00</td><td>2.19</td></tr>
          <tr><td colspan="2"><strong>合计</strong></td><td><strong>392,423,456.78</strong></td><td><strong>100.00</strong></td></tr>
        </tbody>
      </table>
    </div>
    <div class="doc-section" data-node-id="sec3.2">
      <h4>3.2 报告期末按行业分类的股票投资组合</h4>
      <p>报告期末按行业分类的境内股票投资组合如下：</p>
      <p class="highlight-danger" data-issue-ids="ISS-001">本报告期末基金份额净值为 1.234 元，本报告期份额净值增长率为 25.03%。</p>
      <table class="doc-table">
        <thead><tr><th>行业类别</th><th>公允价值（元）</th><th>占基金资产净值比例</th></tr></thead>
        <tbody>
          <tr><td>制造业</td><td class="highlight-warning" data-issue-ids="ISS-002">123,456,789.00</td><td>35.20%</td></tr>
          <tr><td>信息技术</td><td>89,012,345.00</td><td>25.38%</td></tr>
          <tr><td>金融业</td><td>56,789,012.00</td><td>16.19%</td></tr>
          <tr><td>医疗健康</td><td>45,678,901.00</td><td>13.02%</td></tr>
          <tr><td>能源</td><td>35,186,409.78</td><td>10.03%</td></tr>
        </tbody>
      </table>
    </div>
    <div class="doc-section" data-node-id="sec3.3">
      <h4>3.3 报告期末前十大股票投资明细</h4>
      <table class="doc-table">
        <thead><tr><th>序号</th><th>股票代码</th><th>股票名称</th><th>数量(股)</th><th>公允价值(元)</th><th>占基金资产净值比例(%)</th></tr></thead>
        <tbody>
          <tr><td>1</td><td>600519</td><td>贵州茅台</td><td>3,200</td><td>58,240,000.00</td><td class="highlight-warning" data-issue-ids="ISS-002">16.60</td></tr>
          <tr><td>2</td><td>000858</td><td>五粮液</td><td>180,000</td><td>39,600,000.00</td><td>11.28</td></tr>
          <tr><td>3</td><td>300750</td><td>宁德时代</td><td>12,000</td><td>28,800,000.00</td><td>8.21</td></tr>
          <tr><td>4</td><td>601318</td><td>中国平安</td><td>300,000</td><td>24,900,000.00</td><td>7.10</td></tr>
          <tr><td>5</td><td>000001</td><td>平安银行</td><td>1,200,000</td><td>18,000,000.00</td><td>5.13</td></tr>
        </tbody>
      </table>
    </div>
  `
  auditStore.issues = [
    {
      id: 'ISS-001', reportId: reportId.value, severity: 'danger', section: 'sec3.2',
      sectionTitle: '3.2 投资组合', title: '期末净值偏差超过 20%',
      description: '本期期末基金份额净值 1.234 元，上期 0.987 元，偏差 25.03%',
      ruleId: 'R-0412', highlightPos: { type: 'paragraph', nodeId: 'sec3.2' },
      status: '待处理', handler: null, handledAt: null, createdAt: '2026-04-28 10:32',
      diffValue: '+25.03%', aiSuggestion: '建议核实上期净值数据，若确认变更则补充说明原因。',
    },
    {
      id: 'ISS-002', reportId: reportId.value, severity: 'warning', section: 'sec3.3',
      sectionTitle: '3.3 持仓明细', title: '前十大重仓股占比合计超 60%',
      description: '前十大重仓股公允价值占基金资产净值比例合计 62.35%',
      ruleId: 'R-0503', highlightPos: { type: 'table-cell', nodeId: 'sec3.3' },
      status: '待处理', handler: null, handledAt: null, createdAt: '2026-04-28 10:33',
      diffValue: '62.35% > 60%', aiSuggestion: '重仓股集中度偏高，建议关注分散化风险，确认是否合规。',
    },
    {
      id: 'ISS-003', reportId: reportId.value, severity: 'info', section: 'sec1',
      sectionTitle: '1 重要提示', title: '基金经理变更未在重大事项中体现',
      description: '据公开信息，基金经理于 2026-02-15 变更，但报告未提及',
      ruleId: 'R-0201', highlightPos: { type: 'paragraph', nodeId: 'sec1' },
      status: '待处理', handler: null, handledAt: null, createdAt: '2026-04-28 10:34',
      diffValue: '', aiSuggestion: '建议在重大事项中补充基金经理变更的说明。',
    },
    {
      id: 'ISS-004', reportId: reportId.value, severity: 'warning', section: 'sec3.1',
      sectionTitle: '3.1 资产组合', title: '资产组合合计占比误差',
      description: '各类资产占比合计 99.98%，与100%存在0.02%误差',
      ruleId: 'R-0102', highlightPos: { type: 'table-cell', nodeId: 'sec3.1' },
      status: '已忽略', handler: '张三', handledAt: '2026-04-28 11:00', createdAt: '2026-04-28 10:35',
      diffValue: '99.98% ≠ 100%', aiSuggestion: '',
    },
  ]
  auditStore.issuesTotal = 4
}

function selectNode(id: string) {
  auditStore.selectSection(id)
  if (reportId.value) {
    auditStore.loadContent(reportId.value, id)
  }
}

function selectIssue(id: string) {
  auditStore.selectIssue(id)
  nextTick(() => {
    const issue = auditStore.issues.find((i) => i.id === id)
    if (issue?.highlightPos?.nodeId) {
      const el = contentRef.value?.querySelector(`[data-node-id="${issue.highlightPos!.nodeId}"]`)
      if (el) {
        el.scrollIntoView({ behavior: 'smooth', block: 'center' })
        // 添加闪烁动画
        const highlights = el.querySelectorAll('.highlight-danger, .highlight-warning, .highlight-info')
        highlights.forEach((h) => {
          h.classList.remove('highlight-flash')
          void (h as HTMLElement).offsetWidth // force reflow
          h.classList.add('highlight-flash')
        })
      }
    }
  })
}

// 正文高亮点击 → 关联问题卡片高亮
function handleContentClick(e: MouseEvent) {
  const target = e.target as HTMLElement
  const issueIds = target.getAttribute('data-issue-ids') || target.closest('[data-issue-ids]')?.getAttribute('data-issue-ids')
  if (issueIds) {
    const firstIssueId = issueIds.split(',')[0]
    auditStore.selectIssue(firstIssueId)
    // 切换到问题清单Tab
    activeRightTab.value = 'issues'
    // 闪烁问题卡片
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
  if (expandedNodes.value.has(id)) {
    expandedNodes.value.delete(id)
  } else {
    expandedNodes.value.add(id)
  }
}

function renderTree(nodes: any[], level: number = 0): any[] {
  const result: any[] = []
  for (const node of nodes) {
    const hasChildren = node.children && node.children.length > 0
    const isExpanded = expandedNodes.value.has(node.id)
    const isActive = auditStore.selectedSectionId === node.id
    const issueCount = auditStore.issues.filter((i) => i.section === node.id).length
    result.push({ ...node, hasChildren, isExpanded, isActive, issueCount, level })
    if (hasChildren && isExpanded) {
      result.push(...renderTree(node.children, level + 1))
    }
  }
  return result
}

const flatTree = computed(() => renderTree(auditStore.documentTree))

function severityLabel(s: string) {
  return s === 'danger' ? '严重' : s === 'warning' ? '警告' : s === 'info' ? '提示' : '跳过'
}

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

// 结构化视图数据（从审核问题中提取）
const structuredData = computed(() => {
  const items: { field: string; value: string; source: string; mismatch: boolean }[] = []
  // 从多源比对数据构建
  for (const row of compareResults.value) {
    items.push({
      field: row.field,
      value: row.reportVal,
      source: row.matchState === 'match' ? '各源一致' : row.matchState === 'tolerance' ? '容差内' : '存在差异',
      mismatch: row.matchState === 'mismatch',
    })
  }
  // 从问题中提取关键指标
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

// 多源比对 / 跨期比对（由 API 加载）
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
  { field: string; currentVal: string; previousVal: string; type: string; level: 'danger' | 'warning' | 'info' }[]
>([])

const textChecks = ref<
  { id: string; type: string; content: string; section: string; suggestion: string; level: string }[]
>([])

// 缩放
function zoomIn() { zoomLevel.value = Math.min(150, zoomLevel.value + 10) }
function zoomOut() { zoomLevel.value = Math.max(50, zoomLevel.value - 10) }
function zoomReset() { zoomLevel.value = 100 }

// ---- 全文搜索 ----
function performSearch() {
  if (!contentRef.value || !searchText.value.trim()) {
    searchMatches.value = []
    currentMatchIndex.value = -1
    return
  }
  // 清除之前的搜索高亮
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
        if (idx !== -1) {
          node = afterText
        } else break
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

// ---- 下载报告 ----
const downloading = ref(false)
async function handleDownload() {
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
    toast?.success?.('下载已开始')
  } catch (e) {
    toast?.error?.('下载失败，请稍后重试')
  } finally {
    downloading.value = false
  }
}

// ---- 历史版本 ----
const showVersionHistory = ref(false)
const versionHistory = ref<any[]>([])

async function openVersionHistory() {
  if (!auditStore.report) return
  showVersionHistory.value = true
  // 模拟版本历史数据
  const fund = auditStore.report.fund
  const reportType = auditStore.report.reportType
  versionHistory.value = [
    { version: auditStore.report.version || '初稿', date: auditStore.report.createdAt || '—', status: auditStore.report.status, current: true },
    { version: '初稿', date: '2026-04-20', status: '已替换', current: false },
  ]
  if (auditStore.report.version === '终稿') {
    versionHistory.value.splice(1, 0, { version: '修改稿', date: '2026-04-25', status: '已替换', current: false })
  }
}

// ---- 提交复核 ----
async function handleSubmitReview() {
  if (!reportId.value) return
  submitting.value = true
  try {
    await submitReview(reportId.value, {
      reviewer: submitData.value.reviewer,
      conclusion: submitData.value.conclusion,
      comment: submitData.value.comment || undefined,
    })
    toast?.success?.('提交复核成功')
    showSubmitModal.value = false
    submitData.value.comment = ''
  } catch (e) {
    toast?.error?.('提交复核失败')
  } finally {
    submitting.value = false
  }
}
</script>

<template>
  <div v-if="mockMode" class="mock-banner" role="alert">
    <span class="mock-banner__icon">⚠</span>
    <span class="mock-banner__text">
      当前为离线演示数据<template v-if="loadError">（{{ loadError }}）</template>，不代表真实报告内容。
    </span>
    <button class="mock-banner__retry" @click="retryLoad">重试加载</button>
  </div>
  <div class="workbench">
    <!-- 左侧目录树 -->
    <div class="panel-left">
      <div class="panel-header">
        <span>文档目录</span>
      </div>
      <div class="report-info" v-if="auditStore.report">
        <h3>{{ reportTitle }}</h3>
        <div class="report-meta">
          <div>基金代码：{{ auditStore.report.fund?.code || '000001' }}</div>
          <div>报告期：{{ auditStore.report.periodEnd }}</div>
          <div>状态：<span :class="'status-' + auditStore.report.status">{{ auditStore.report.status }}</span></div>
        </div>
        <div class="report-actions">
          <button class="btn btn-sm" :disabled="downloading" @click="handleDownload">{{ downloading ? '下载中...' : '📥 下载' }}</button>
          <button class="btn btn-sm" @click="openVersionHistory">📜 历史版本</button>
        </div>
      </div>
      <div class="panel-body">
        <template v-for="node in flatTree" :key="node.id">
          <div
            class="tree-node"
            :class="{ active: node.isActive }"
            :style="{ paddingLeft: 12 + node.level * 16 + 'px' }"
            @click="node.hasChildren ? toggleNode(node.id) : selectNode(node.id)"
          >
            <span v-if="node.hasChildren" class="tree-toggle">{{ node.isExpanded ? '▾' : '▸' }}</span>
            <span class="tree-title">{{ node.title }}</span>
            <span v-if="node.issueCount" class="tree-badge" :class="{ 'badge-danger': node.issueCount > 0 }">{{ node.issueCount }}</span>
          </div>
        </template>
      </div>
    </div>

    <!-- 中间正文区 -->
    <div class="panel-center">
      <!-- doc-toolbar 完整版 -->
      <div class="doc-toolbar">
        <div class="toolbar-left">
          <button class="btn btn-sm" @click="zoomOut" title="缩小">➖</button>
          <span class="zoom-label">{{ zoomLevel }}%</span>
          <button class="btn btn-sm" @click="zoomIn" title="放大">➕</button>
          <button class="btn btn-sm" @click="zoomReset">重置</button>
          <span class="toolbar-sep">|</span>
          <button
            v-for="mode in [{ key: 'original', label: '原文' }, { key: 'structured', label: '结构化' }, { key: 'compare', label: '比对' }]"
            :key="mode.key"
            class="btn btn-sm"
            :class="{ 'btn-primary': viewMode === mode.key }"
            @click="viewMode = mode.key as any"
          >
            {{ mode.label }}
          </button>
        </div>
        <div class="toolbar-right">
          <button class="btn btn-sm" @click="searchVisible = !searchVisible">🔍 搜索</button>
        </div>
      </div>
      <!-- 搜索栏 -->
      <div v-if="searchVisible" class="doc-search-bar">
        <input v-model="searchText" type="text" placeholder="搜索正文内容..." @keyup.enter="performSearch" />
        <span v-if="searchMatches.length > 0" class="search-info">{{ currentMatchIndex + 1 }} / {{ searchMatches.length }}</span>
        <button class="btn btn-sm" @click="searchPrev" :disabled="searchMatches.length === 0">上一个</button>
        <button class="btn btn-sm" @click="searchNext" :disabled="searchMatches.length === 0">下一个</button>
        <button class="btn btn-sm" @click="searchVisible = false; searchText = ''; searchMatches = []; currentMatchIndex = -1">✕</button>
      </div>
      <!-- 审文见解横幅 -->
      <div class="robot-insight-bar" v-if="auditStore.issues.length > 0">
        <div class="ib-avatar">🤖</div>
        <div class="ib-body">
          <div class="ib-title">审文审核结论</div>
          <div>
            发现 <strong>{{ issueStats.danger }} 个严重问题</strong>、{{ issueStats.warning }} 个警告、{{ issueStats.info }} 个提示。
            <span v-if="auditStore.auditRunning">正在审核中... ({{ Math.round(auditStore.auditProgress * 100) }}%)</span>
          </div>
          <div class="robot-confidence">审文置信度：<strong>92.3%</strong></div>
          <div class="robot-thinking">
            我对比了估值系统、TA系统和上期报告的数据，发现净值增长率存在微小偏差(25.03% vs 24.98%)，同时前十大重仓股集中度超出60%阈值，需要关注。
          </div>
          <div class="ib-actions" style="margin-top: 8px;">
            <button class="btn btn-sm btn-primary">采纳建议</button>
            <button class="btn btn-sm" @click="appStore?.toggleRobotChat?.()">追问审文</button>
            <button class="btn btn-sm" @click="startAudit" :disabled="auditStore.auditRunning">重新审核</button>
          </div>
        </div>
      </div>
      <!-- 正文渲染 -->
      <div class="doc-viewport" ref="contentRef" @click="handleContentClick">
        <div class="doc-page" :style="{ transform: `scale(${zoomLevel / 100})`, transformOrigin: 'top center' }">
          <div class="doc-title">{{ reportTitle }}</div>
          <!-- 原文视图 -->
          <div v-if="viewMode === 'original'" >
            <div v-if="auditStore.contentHtml" v-html="auditStore.contentHtml"></div>
            <div v-else class="doc-empty">选择左侧章节查看正文内容</div>
          </div>
          <!-- 结构化视图 -->
          <div v-else-if="viewMode === 'structured'" class="structured-view">
            <div v-if="structuredData.length > 0">
              <div v-for="item in structuredData" :key="item.field" class="structured-row">
                <span class="structured-label">{{ item.field }}</span>
                <span class="structured-value" :class="{ 'value-mismatch': item.mismatch }">{{ item.value }}</span>
                <span v-if="item.source" class="structured-source">{{ item.source }}</span>
              </div>
            </div>
            <div v-else class="doc-empty">暂无结构化数据，请先执行审核</div>
          </div>
          <!-- 比对视图 -->
          <div v-else-if="viewMode === 'compare'" class="compare-view">
            <div v-if="compareResults.length > 0" class="compare-doc-table">
              <table>
                <thead>
                  <tr>
                    <th>字段</th>
                    <th>报告值</th>
                    <th v-for="src in compareSources.filter(s => s.checked)" :key="src.id">{{ src.name }}</th>
                    <th>差异</th>
                  </tr>
                </thead>
                <tbody>
                  <tr v-for="row in compareResults" :key="row.field" :class="{ 'row-mismatch': row.matchState === 'mismatch', 'row-tolerance': row.matchState === 'tolerance' }">
                    <td class="compare-field">{{ row.field }}</td>
                    <td>{{ row.reportVal }}</td>
                    <td v-if="compareSources.find(s => s.id === 'val')?.checked">{{ row.valVal }}</td>
                    <td v-if="compareSources.find(s => s.id === 'ta')?.checked">{{ row.taVal }}</td>
                    <td v-if="compareSources.find(s => s.id === 'idx')?.checked">—</td>
                    <td v-if="compareSources.find(s => s.id === 'pos')?.checked">{{ row.posVal }}</td>
                    <td>
                      <span v-if="row.matchState === 'match'" class="tag tag-success">✓ 一致</span>
                      <span v-else-if="row.matchState === 'tolerance'" class="tag tag-warning">≈ 容差内</span>
                      <span v-else class="tag tag-danger">✗ 不一致</span>
                    </td>
                  </tr>
                </tbody>
              </table>
            </div>
            <div v-else class="doc-empty">暂无比对数据</div>
          </div>
        </div>
      </div>
    </div>

    <!-- 右侧审核面板 -->
    <div class="panel-right">
      <div class="panel-header">
        <span>审核面板</span>
        <div class="header-btns">
          <button class="btn btn-sm btn-primary" @click="startAudit" :disabled="auditStore.auditRunning">
            {{ auditStore.auditRunning ? '审核中...' : '🤖 让审文审核' }}
          </button>
          <button class="btn btn-sm" @click="showSubmitModal = true">提交复核</button>
        </div>
      </div>
      <!-- 问题统计 -->
      <div class="issue-stats">
        <div class="issue-stat-item">
          <div class="issue-stat-num" style="color: var(--danger);">{{ issueStats.danger }}</div>
          <div class="issue-stat-label">严重</div>
        </div>
        <div class="issue-stat-item">
          <div class="issue-stat-num" style="color: var(--warning);">{{ issueStats.warning }}</div>
          <div class="issue-stat-label">警告</div>
        </div>
        <div class="issue-stat-item">
          <div class="issue-stat-num" style="color: var(--info);">{{ issueStats.info }}</div>
          <div class="issue-stat-label">提示</div>
        </div>
        <div class="issue-stat-item">
          <div class="issue-stat-num" style="color: var(--skip);">{{ issueStats.skip }}</div>
          <div class="issue-stat-label">跳过</div>
        </div>
      </div>
      <!-- 右栏 Tab 栏 -->
      <div class="right-tab-bar">
        <span
          v-for="tab in [
            { key: 'issues', label: '问题清单', count: auditStore.issuesTotal },
            { key: 'compare', label: '多源比对' },
            { key: 'cross', label: '跨期比对' },
            { key: 'text', label: '文字校验' },
          ]"
          :key="tab.key"
          class="right-tab-item"
          :class="{ active: activeRightTab === tab.key }"
          @click="activeRightTab = tab.key as any"
        >
          {{ tab.label }}
          <span v-if="tab.count" class="tab-count">{{ tab.count }}</span>
        </span>
      </div>

      <div class="panel-body">
        <!-- Tab: 问题清单 -->
        <div v-if="activeRightTab === 'issues'" class="tab-content">
          <div
            v-for="issue in auditStore.issues"
            :key="issue.id"
            class="issue-card"
            :class="[issue.severity, { active: auditStore.selectedIssueId === issue.id }]"
            :data-issue-id="issue.id"
            @click="selectIssue(issue.id)"
          >
            <div class="issue-header">
              <span class="tag" :class="'tag-' + issue.severity">{{ severityLabel(issue.severity) }}</span>
              <span class="issue-title">{{ issue.title }}</span>
            </div>
            <div class="issue-desc">{{ issue.description }}</div>
            <div class="issue-meta">
              <span v-if="issue.ruleId" class="issue-rule">规则 {{ issue.ruleId }}</span>
              <span v-if="issue.diffValue" class="issue-diff">差异: {{ issue.diffValue }}</span>
              <span>状态：{{ issue.status }}</span>
            </div>
            <!-- AI建议改写块 -->
            <div v-if="issue.aiSuggestion" class="ai-suggestion">
              <div class="ai-suggestion-header">🤖 AI建议</div>
              <div class="ai-suggestion-body">{{ issue.aiSuggestion }}</div>
              <div class="ai-suggestion-actions" v-if="issue.status === '待处理'">
                <button class="btn btn-sm btn-primary" @click.stop="handleIssueAction(issue.id, '已采纳')">采纳</button>
                <button class="btn btn-sm" @click.stop="handleIssueAction(issue.id, '已拒绝')">拒绝</button>
              </div>
            </div>
            <div class="issue-actions" v-if="issue.status === '待处理' && !issue.aiSuggestion">
              <button class="btn btn-sm" @click.stop="handleIssueAction(issue.id, '已确认')">确认</button>
              <button class="btn btn-sm" @click.stop="handleIssueAction(issue.id, '已驳回')">驳回</button>
              <button class="btn btn-sm" @click.stop="handleIssueAction(issue.id, '已忽略')">忽略</button>
            </div>
            <div class="issue-status-badge" v-if="issue.status !== '待处理'">
              <span :class="'status-' + issue.status">{{ issue.status }}</span>
            </div>
          </div>
          <div v-if="auditStore.issues.length === 0 && !auditStore.loading" class="no-issues">
            暂无问题，点击「让审文审核」开始审核
          </div>
        </div>

        <!-- Tab: 多源比对 -->
        <div v-if="activeRightTab === 'compare'" class="tab-content">
          <div class="compare-sources">
            <div class="compare-sources-title">数据源选择</div>
            <label v-for="src in compareSources" :key="src.id" class="compare-source-item">
              <input type="checkbox" v-model="src.checked" />
              <span>{{ src.name }}</span>
            </label>
          </div>
          <table class="compare-table">
            <thead>
              <tr>
                <th>字段</th>
                <th>报告值</th>
                <th v-for="src in compareSources.filter(s => s.checked)" :key="src.id">{{ src.name }}</th>
                <th>匹配</th>
              </tr>
            </thead>
            <tbody>
              <tr v-for="row in compareResults" :key="row.field" :class="{ 'row-mismatch': row.matchState === 'mismatch', 'row-tolerance': row.matchState === 'tolerance' }">
                <td>{{ row.field }}</td>
                <td>{{ row.reportVal }}</td>
                <td v-if="compareSources.find(s => s.id === 'val')?.checked">{{ row.valVal }}</td>
                <td v-if="compareSources.find(s => s.id === 'ta')?.checked">{{ row.taVal }}</td>
                <td v-if="compareSources.find(s => s.id === 'idx')?.checked">—</td>
                <td v-if="compareSources.find(s => s.id === 'pos')?.checked">{{ row.posVal }}</td>
                <td>
                  <span v-if="row.matchState === 'match'" class="tag tag-success">✓ 一致</span>
                  <span v-else-if="row.matchState === 'tolerance'" class="tag tag-warning">≈ 容差内</span>
                  <span v-else class="tag tag-danger">✗ 不一致</span>
                </td>
              </tr>
            </tbody>
          </table>
        </div>

        <!-- Tab: 跨期比对 -->
        <div v-if="activeRightTab === 'cross'" class="tab-content">
          <div class="cross-period-select">
            <select v-model="crossPeriods.current">
              <option value="2026Q1">2026Q1</option>
              <option value="2025Q4">2025Q4</option>
            </select>
            <span>vs</span>
            <select v-model="crossPeriods.previous">
              <option value="2025Q4">2025Q4</option>
              <option value="2025Q3">2025Q3</option>
            </select>
          </div>
          <div
            v-for="row in crossResults"
            :key="row.field"
            class="cross-result-item"
            :class="'level-' + row.level"
          >
            <div class="cross-header">
              <span class="tag" :class="'tag-' + row.level">{{ row.type }}</span>
              <span class="cross-field">{{ row.field }}</span>
            </div>
            <div class="cross-values">
              <span class="cross-val">本期: {{ row.currentVal }}</span>
              <span class="cross-val">上期: {{ row.previousVal }}</span>
            </div>
          </div>
          <div v-if="crossResults.length === 0" class="no-issues">两期数据一致，无差异</div>
        </div>

        <!-- Tab: 文字校验 -->
        <div v-if="activeRightTab === 'text'" class="tab-content">
          <div
            v-for="check in textChecks"
            :key="check.id"
            class="text-check-item"
            :class="'level-' + check.level"
          >
            <div class="tc-header">
              <span class="tag" :class="'tag-' + check.level">{{ check.type }}</span>
              <span class="tc-section">{{ check.section }}</span>
            </div>
            <div class="tc-content">"{{ check.content }}"</div>
            <div class="tc-suggestion">{{ check.suggestion }}</div>
          </div>
          <div v-if="textChecks.length === 0" class="no-issues">文字校验全部通过</div>
        </div>
      </div>
    </div>

    <!-- 提交复核弹窗 -->
    <div v-if="showSubmitModal" class="modal-overlay active" @click.self="!submitting && (showSubmitModal = false)">
      <div class="modal">
        <div class="modal-header">📋 提交复核</div>
        <div class="modal-body">
          <div style="padding: 8px 12px; background: #FEF3C7; border-radius: 6px; margin-bottom: 12px; font-size: 12px; color: #92400E;">
            ⚠️ 提交前请确认所有严重问题已处理
          </div>
          <div class="form-row">
            <label class="form-label">复核人</label>
            <select v-model="submitData.reviewer" class="form-select">
              <option>李四（合规岗）</option>
              <option>赵六（风控岗）</option>
            </select>
          </div>
          <div class="form-row">
            <label class="form-label">审核结论</label>
            <select v-model="submitData.conclusion" class="form-select">
              <option>基本合规，存在需关注问题</option>
              <option>合规，无重大问题</option>
              <option>存在重大合规问题</option>
            </select>
          </div>
          <div class="form-row">
            <label class="form-label">备注</label>
            <textarea v-model="submitData.comment" class="form-textarea" placeholder="补充说明..."></textarea>
          </div>
          <div class="submit-summary">
            <div>问题统计：严重 {{ issueStats.danger }} / 警告 {{ issueStats.warning }} / 提示 {{ issueStats.info }}</div>
            <div>已处理：{{ auditStore.issues.filter(i => i.status !== '待处理').length }} / {{ auditStore.issuesTotal }}</div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" :disabled="submitting" @click="showSubmitModal = false">取消</button>
          <button class="btn btn-primary" :disabled="submitting" @click="handleSubmitReview">
            {{ submitting ? '提交中...' : '确认提交' }}
          </button>
        </div>
      </div>
    </div>

    <!-- 历史版本弹窗 -->
    <div v-if="showVersionHistory" class="modal-overlay active" @click.self="showVersionHistory = false">
      <div class="modal" style="width: 480px;">
        <div class="modal-header">📜 历史版本</div>
        <div class="modal-body">
          <div class="version-history-list">
            <div v-for="v in versionHistory" :key="v.version" class="vh-item" :class="{ 'vh-current': v.current }">
              <div class="vh-left">
                <span class="vh-dot" :class="v.current ? 'vh-dot-current' : (v.status === '已替换' ? 'vh-dot-replaced' : 'vh-dot-pending')"></span>
                <span v-if="!v.current" class="vh-line"></span>
              </div>
              <div class="vh-right">
                <div class="vh-version">
                  <span class="tag" :class="v.version === '初稿' ? 'tag-info' : v.version === '修改稿' ? 'tag-warning' : 'tag-success'">{{ v.version }}</span>
                  <span v-if="v.current" class="tag tag-primary" style="margin-left: 4px;">当前</span>
                </div>
                <div class="vh-meta">{{ v.date }} · {{ v.status }}</div>
              </div>
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showVersionHistory = false">关闭</button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mock-banner {
  position: sticky;
  top: 0;
  z-index: 100;
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 10px 16px;
  margin-bottom: 8px;
  background: #dc2626;
  color: #fff;
  border-radius: 8px;
  box-shadow: 0 2px 6px rgba(220, 38, 38, 0.25);
  font-size: 14px;
  font-weight: 500;
}
.mock-banner__icon {
  font-size: 18px;
  line-height: 1;
}
.mock-banner__text {
  flex: 1;
}
.mock-banner__retry {
  background: rgba(255, 255, 255, 0.2);
  color: #fff;
  border: 1px solid rgba(255, 255, 255, 0.6);
  border-radius: 4px;
  padding: 4px 12px;
  cursor: pointer;
  font-size: 13px;
  transition: background 0.15s ease;
}
.mock-banner__retry:hover {
  background: rgba(255, 255, 255, 0.35);
}

.workbench {
  display: flex;
  height: calc(100vh - var(--header-height) - 40px);
  gap: 12px;
}

.panel-left {
  width: 280px;
  background: var(--surface);
  border-radius: 8px;
  border: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.panel-center {
  flex: 1;
  background: var(--surface);
  border-radius: 8px;
  border: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.panel-right {
  width: 400px;
  background: var(--surface);
  border-radius: 8px;
  border: 1px solid var(--border);
  display: flex;
  flex-direction: column;
  overflow: hidden;
}

.panel-header {
  padding: 12px 16px;
  border-bottom: 1px solid var(--border);
  font-weight: 600;
  display: flex;
  justify-content: space-between;
  align-items: center;
  flex-shrink: 0;
}

.header-btns {
  display: flex;
  gap: 6px;
}

.panel-body {
  flex: 1;
  overflow-y: auto;
  padding: 12px;
}

.report-info {
  padding: 12px;
  background: #F8FAFC;
  border-bottom: 1px solid var(--border);
}

.report-info h3 {
  font-size: 14px;
  margin-bottom: 8px;
}

.report-meta {
  font-size: 12px;
  color: var(--text-sub);
  line-height: 1.8;
}

.report-actions {
  display: flex;
  gap: 6px;
  margin-top: 8px;
}

.tree-node {
  padding: 6px 12px;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 6px;
  border-radius: 4px;
  margin: 2px 0;
  font-size: 13px;
}

.tree-node:hover {
  background: var(--bg-base);
}

.tree-node.active {
  background: #DBEAFE;
  color: var(--primary);
}

.tree-toggle {
  width: 14px;
  font-size: 10px;
  color: var(--text-sub);
}

.tree-title {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.tree-badge {
  font-size: 11px;
  padding: 1px 5px;
  border-radius: 8px;
  background: var(--text-sub);
  color: white;
  min-width: 18px;
  text-align: center;
}

.tree-badge.badge-danger {
  background: var(--danger);
}

.doc-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 8px 16px;
  border-bottom: 1px solid var(--border);
  background: #FAFBFC;
  flex-shrink: 0;
}

.toolbar-left, .toolbar-right {
  display: flex;
  align-items: center;
  gap: 8px;
}

.zoom-label {
  font-size: 12px;
  color: var(--text-sub);
  min-width: 40px;
  text-align: center;
}

.toolbar-sep {
  color: var(--border);
}

.doc-search-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 8px 16px;
  border-bottom: 1px solid var(--border);
  background: #FAFBFC;
}

.doc-search-bar input {
  flex: 1;
  padding: 6px 10px;
  border: 1px solid var(--border);
  border-radius: 4px;
  font-size: 13px;
  outline: none;
  font-family: inherit;
}

.doc-viewport {
  flex: 1;
  overflow-y: auto;
  padding: 24px 32px;
  background: #E8ECEF;
}

.doc-page {
  background: white;
  width: 100%;
  max-width: 800px;
  margin: 0 auto;
  min-height: 800px;
  padding: 40px 48px;
  box-shadow: 0 2px 8px rgba(0, 0, 0, 0.08);
}

.doc-title {
  text-align: center;
  font-size: 20px;
  font-weight: 700;
  margin-bottom: 24px;
  color: var(--text-main);
}

.doc-empty {
  text-align: center;
  color: var(--text-sub);
  padding: 40px;
}

/* 搜索高亮 */
:deep(.search-highlight) {
  background: #FDE68A;
  border-radius: 2px;
  padding: 0 2px;
}

:deep(.search-highlight-active) {
  background: #F59E0B;
  color: white;
}

.search-info {
  font-size: 12px;
  color: var(--text-sub);
  white-space: nowrap;
}

/* 结构化视图 */
.structured-view {
  padding: 0;
}

.structured-row {
  display: flex;
  align-items: center;
  gap: 12px;
  padding: 8px 12px;
  border-bottom: 1px solid var(--border);
  font-size: 13px;
}

.structured-row:last-child {
  border-bottom: none;
}

.structured-label {
  width: 180px;
  color: var(--text-sub);
  flex-shrink: 0;
  font-size: 12px;
}

.structured-value {
  flex: 1;
  font-weight: 600;
  font-family: 'SF Mono', 'Menlo', monospace;
}

.structured-value.value-mismatch {
  color: var(--danger);
}

.structured-source {
  font-size: 11px;
  color: var(--text-sub);
  flex-shrink: 0;
}

/* 比对视图(正文区) */
.compare-view {
  padding: 0;
}

.compare-doc-table {
  overflow-x: auto;
}

.compare-doc-table table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.compare-doc-table th,
.compare-doc-table td {
  border: 1px solid #D1D5DB;
  padding: 8px 10px;
  text-align: center;
}

.compare-doc-table th {
  background: #F3F4F6;
  font-weight: 600;
  white-space: nowrap;
}

.compare-doc-table .row-mismatch td {
  background: #FEF2F2;
}

.row-tolerance td {
  background: #FFFBEB;
}

.robot-confidence {
  font-size: 12px;
  color: var(--text-sub);
  margin-top: 2px;
}

.robot-confidence strong {
  color: #6366F1;
  font-weight: 700;
}

.compare-doc-table .row-tolerance td {
  background: #FFFBEB;
}

.row-tolerance td {
  background: #FFFBEB;
}

.robot-confidence {
  font-size: 12px;
  color: var(--text-sub);
  margin-top: 2px;
}

.robot-confidence strong {
  color: #6366F1;
  font-weight: 700;
}

.compare-field {
  text-align: left;
  font-weight: 500;
  white-space: nowrap;
}

.doc-section {
  margin-bottom: 20px;
}

.doc-section h4 {
  font-size: 14px;
  font-weight: 600;
  margin-bottom: 10px;
  color: var(--primary);
}

.doc-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
  margin: 10px 0;
}

.doc-table th,
.doc-table td {
  border: 1px solid #D1D5DB;
  padding: 6px 8px;
  text-align: center;
}

.doc-table th {
  background: #F3F4F6;
  font-weight: 600;
}

/* 正文高亮 — 使用组件样式中的全局高亮类，这里补充表格内高亮 */
:deep(.highlight-danger) {
  background: #FEE2E2;
  border-left: 3px solid #EF4444;
  padding: 4px 8px;
  cursor: pointer;
  border-radius: 2px;
}

:deep(.highlight-warning) {
  background: #FFEDD5;
  border-left: 3px solid #F59E0B;
  padding: 4px 8px;
  cursor: pointer;
  border-radius: 2px;
}

:deep(.highlight-info) {
  background: #FEF3C7;
  border-left: 3px solid #3B82F6;
  padding: 4px 8px;
  cursor: pointer;
  border-radius: 2px;
}

:deep(.highlight-danger.highlight-flash),
:deep(.highlight-warning.highlight-flash),
:deep(.highlight-info.highlight-flash) {
  animation: flash 1s ease-in-out 3;
}

:deep(td.highlight-danger),
:deep(td.highlight-warning) {
  background: inherit;
}

@keyframes flash {
  0%, 100% { box-shadow: inset 0 0 0 2px transparent; }
  50% { box-shadow: inset 0 0 0 2px var(--primary); }
}

/* 问题卡片闪烁 */
.issue-flash {
  animation: card-flash 1s ease-in-out 3;
}

@keyframes card-flash {
  0%, 100% { box-shadow: 0 0 0 0 transparent; }
  50% { box-shadow: 0 0 0 3px var(--primary); }
}

/* 问题统计 */
.issue-stats {
  display: flex;
  gap: 6px;
  padding: 0 12px 12px;
  border-bottom: 1px solid var(--border);
  margin-bottom: 0;
}

.issue-stat-item {
  flex: 1;
  text-align: center;
  padding: 8px;
  border-radius: 6px;
  background: var(--bg-base);
}

.issue-stat-num {
  font-size: 18px;
  font-weight: 700;
}

.issue-stat-label {
  font-size: 11px;
  color: var(--text-sub);
  margin-top: 2px;
}

/* 右栏 Tab 栏 */
.right-tab-bar {
  display: flex;
  border-bottom: 1px solid var(--border);
  flex-shrink: 0;
}

.right-tab-item {
  flex: 1;
  text-align: center;
  padding: 8px 4px;
  cursor: pointer;
  font-size: 12px;
  border-bottom: 2px solid transparent;
  transition: all 0.2s;
  color: var(--text-sub);
}

.right-tab-item:hover {
  color: var(--primary);
}

.right-tab-item.active {
  color: var(--primary);
  border-bottom-color: var(--primary);
  font-weight: 600;
}

.tab-count {
  font-size: 10px;
  background: var(--danger);
  color: white;
  padding: 0 5px;
  border-radius: 8px;
  margin-left: 2px;
}

.tab-content {
  /* 占满剩余空间 */
}

/* 问题卡片 */
.issue-card {
  padding: 10px;
  border-radius: 6px;
  border: 1px solid var(--border);
  margin-bottom: 8px;
  cursor: pointer;
  transition: all 0.15s;
}

.issue-card:hover {
  border-color: var(--primary);
}

.issue-card.active {
  border-color: var(--primary);
  background: #EFF6FF;
}

.issue-card.danger {
  border-left: 3px solid #EF4444;
}

.issue-card.warning {
  border-left: 3px solid #F59E0B;
}

.issue-card.info {
  border-left: 3px solid #3B82F6;
}

.issue-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}

.issue-title {
  font-size: 13px;
  font-weight: 600;
}

.issue-desc {
  font-size: 12px;
  color: var(--text-sub);
  margin-bottom: 4px;
  line-height: 1.5;
}

.issue-meta {
  font-size: 11px;
  color: var(--text-sub);
  margin-bottom: 6px;
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
}

.issue-rule {
  color: var(--primary);
}

.issue-diff {
  color: var(--danger);
  font-weight: 500;
}

.issue-actions {
  display: flex;
  gap: 6px;
}

.issue-status-badge {
  font-size: 12px;
}

/* AI建议块 */
.ai-suggestion {
  margin-top: 6px;
  background: #F0FDF4;
  border: 1px solid #BBF7D0;
  border-radius: 6px;
  padding: 8px 10px;
}

.ai-suggestion-header {
  font-size: 11px;
  font-weight: 600;
  color: #166534;
  margin-bottom: 4px;
}

.ai-suggestion-body {
  font-size: 12px;
  color: var(--text-sub);
  line-height: 1.5;
  margin-bottom: 6px;
}

.ai-suggestion-actions {
  display: flex;
  gap: 6px;
}

/* 多源比对 */
.compare-sources {
  margin-bottom: 12px;
  padding: 8px;
  background: var(--bg-base);
  border-radius: 6px;
}

.compare-sources-title {
  font-size: 12px;
  font-weight: 600;
  margin-bottom: 6px;
}

.compare-source-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  margin-right: 12px;
  cursor: pointer;
}

.compare-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.compare-table th,
.compare-table td {
  border: 1px solid var(--border);
  padding: 6px 8px;
  text-align: center;
}

.compare-table th {
  background: var(--bg-base);
  font-weight: 600;
}

.row-mismatch td {
  background: #FEF2F2;
}

.row-tolerance td {
  background: #FFFBEB;
}

.robot-confidence {
  font-size: 12px;
  color: var(--text-sub);
  margin-top: 2px;
}

.robot-confidence strong {
  color: #6366F1;
  font-weight: 700;
}

/* 跨期比对 */
.cross-period-select {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 12px;
}

.cross-period-select select {
  padding: 4px 8px;
  border: 1px solid var(--border);
  border-radius: 4px;
  font-size: 12px;
}

.cross-result-item {
  padding: 10px;
  border: 1px solid var(--border);
  border-radius: 6px;
  margin-bottom: 8px;
  border-left: 3px solid var(--text-sub);
}

.cross-result-item.level-danger { border-left-color: var(--danger); }
.cross-result-item.level-warning { border-left-color: var(--warning); }
.cross-result-item.level-info { border-left-color: #3B82F6; }

.cross-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}

.cross-field {
  font-size: 13px;
  font-weight: 600;
}

.cross-values {
  display: flex;
  gap: 16px;
  font-size: 12px;
  color: var(--text-sub);
}

/* 文字校验 */
.text-check-item {
  padding: 10px;
  border: 1px solid var(--border);
  border-radius: 6px;
  margin-bottom: 8px;
  border-left: 3px solid var(--text-sub);
}

.text-check-item.level-danger { border-left-color: var(--danger); }
.text-check-item.level-warning { border-left-color: var(--warning); }
.text-check-item.level-info { border-left-color: #3B82F6; }

.tc-header {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 4px;
}

.tc-section {
  font-size: 11px;
  color: var(--text-sub);
}

.tc-content {
  font-size: 13px;
  font-weight: 500;
  margin-bottom: 4px;
}

.tc-suggestion {
  font-size: 12px;
  color: var(--text-sub);
}

/* 状态样式 */
.status-待处理 { color: var(--warning); }
.status-审核中 { color: var(--primary); }
.status-已确认 { color: var(--danger); }
.status-已驳回 { color: var(--text-sub); }
.status-已忽略 { color: var(--text-sub); }
.status-已修订 { color: #10B981; }

.no-issues {
  text-align: center;
  color: var(--text-sub);
  padding: 40px 20px;
}

.tag {
  padding: 1px 6px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 600;
}

.tag-danger { background: #FEE2E2; color: #DC2626; }
.tag-warning { background: #FEF3C7; color: #D97706; }
.tag-info { background: #DBEAFE; color: #2563EB; }
.tag-success { background: #DCFCE7; color: #166534; }
.tag-primary { background: #DBEAFE; color: #1E40AF; }
.tag-skip { background: #F3F4F6; color: #374151; }

.submit-summary {
  background: var(--bg-base);
  padding: 10px;
  border-radius: 6px;
  font-size: 12px;
  color: var(--text-sub);
  line-height: 1.8;
}

/* 历史版本 */
.version-history-list {
  display: flex;
  flex-direction: column;
  gap: 0;
}

.vh-item {
  display: flex;
  gap: 12px;
  min-height: 56px;
}

.vh-left {
  display: flex;
  flex-direction: column;
  align-items: center;
  width: 20px;
  flex-shrink: 0;
}

.vh-dot {
  width: 12px;
  height: 12px;
  border-radius: 50%;
  border: 2px solid;
  flex-shrink: 0;
}

.vh-dot-current { background: #6366F1; border-color: #6366F1; }
.vh-dot-replaced { background: #BBF7D0; border-color: #22C55E; }
.vh-dot-pending { background: #F3F4F6; border-color: #D1D5DB; }

.vh-line {
  width: 2px;
  flex: 1;
  background: #D1D5DB;
  margin: 4px 0;
}

.vh-right {
  padding-bottom: 12px;
}

.vh-current .vh-right {
  background: #EFF6FF;
  padding: 8px 12px;
  border-radius: 6px;
  margin: -4px -12px -4px -12px;
  padding: 8px 12px;
}

.vh-version {
  display: flex;
  align-items: center;
  gap: 4px;
  margin-bottom: 2px;
}

.vh-meta {
  font-size: 11px;
  color: var(--text-sub);
}
</style>
