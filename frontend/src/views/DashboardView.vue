<script setup lang="ts">
/**
 * 首页仪表盘
 * 增强版：完整流程监控 + 系统动态 + 数据源状态 + 审文工作日记
 * 已对接真实 API，对照原型前端页面设计.html还原
 */
import { ref, computed, onMounted, onUnmounted, inject } from 'vue'
import { useRouter } from 'vue-router'
import { useAppStore } from '@/stores/app'
import { getDashboard, getSummary } from '@/api/analytics'
import { listReports } from '@/api/report'
import { listIssues } from '@/api/issue'
import { getRobotDiary } from '@/api/robot'
import { getScannerStatus, startScanner, stopScanner } from '@/api/scanner'
import { triggerScan, getScanLogs, updateScanClassification } from '@/api/scan_task'
import { sanitizeChatHtml } from '@/utils/sanitize'

const router = useRouter()
const appStore = useAppStore()
const toast: any = inject('toast')

const activeTaskTab = ref('pending')

// KPI 数据
const kpiData = ref({
  pendingReports: 0,
  pendingIssues: 0,
  disclosureProgress: 65,
  ruleHitRate: 0,
  pendingReportsDelta: 0,
  pendingIssuesDelta: 0,
  ruleHitRateDelta: 0,
})

// 流程监控阶段数据
const pipelineStages = ref([
  { icon: '📥', label: '文件读取', total: 0, done: 0, pct: 0, status: 'completed', sub: '平均 2.4s/份' },
  { icon: '📂', label: '文件分拣', total: 0, done: 0, pct: 0, status: 'completed', sub: '按基金/期次归类' },
  { icon: '🔍', label: '信息提取', total: 0, done: 0, pct: 0, status: 'completed', sub: '表格/段落结构化' },
  { icon: '🤖', label: '审文审核', total: 0, done: 0, pct: 0, status: 'current', sub: '调用 284 条规则' },
  { icon: '✅', label: '结果复核', total: 0, done: 0, pct: 0, status: 'pending', sub: '待复核' },
])

// 吞吐速率
const throughput = ref({ today: 23, avg: 18, peak: 31 })

// 批次概览统计
const batchOverview = ref({
  todayBatches: 32,
  processing: 28,
  completed: 14,
  paused: 1,
})

// 实时活动日志
const activityLogs = ref<any[]>([])

// 数据源状态
const dataSources = ref([
  { name: '估值/核算系统', status: 'normal', statusText: '正常' },
  { name: 'TA/注册登记系统', status: 'normal', statusText: '正常' },
  { name: '投资交易/持仓系统', status: 'normal', statusText: '正常' },
  { name: '指数行情系统', status: 'delayed', statusText: '延迟 12min' },
  { name: '产品主数据系统', status: 'normal', statusText: '正常' },
])

// 审文工作日记（从后端获取）
const robotDiary = ref<{ time: string; content: string; thinking: string; expanded: boolean }[]>([])

/** 将后端返回的纯文本（**bold** 语义标记）转为带样式的安全 HTML */
function renderDiaryContent(text: string): string {
  const html = text
    .replace(/\*\*(.+?)\*\*/g, '<strong class="diary-highlight">$1</strong>')
  return sanitizeChatHtml(html)
}

// 吞吐趋势数据（近1小时，每5分钟一个点）
const throughputTrend = ref<number[]>([3, 5, 4, 6, 8, 7, 5, 9, 6, 4, 7, 8])

// 待办任务
const pendingTasks = ref<any[]>([])
// 待处理问题列表
const pendingIssuesList = ref<any[]>([])

// 根据 activeTaskTab 返回当前应显示的任务列表
const currentTaskList = computed(() => {
  if (activeTaskTab.value === 'processing') return pendingIssuesList.value
  return pendingTasks.value
})

// 待处理问题 severity 分布（来自后端）
const pendingIssueSeverity = ref({ danger: 0, warning: 0, info: 0 })

// ===== 任务日志 =====
const scanLogs = ref<any[]>([])
const scanLogPage = ref(1)
const scanLogPageSize = 5
const scanLogTotal = ref(0)
const scanLogTotalPages = ref(0)
const scanLogFilterStatus = ref('')
const scanLogLoading = ref(false)

// 纠正分类弹窗
const classifyModalVisible = ref(false)
const classifyTarget = ref<any>(null)
const classifyNewType = ref('')
const classifySubmitting = ref(false)

function scanStatusText(status: string): string {
  const map: Record<string, string> = {
    pending: '待处理', scanned: '已扫描', classified: '已分类',
    parsing: '解析中', audited: '已审核', failed: '失败', ignored: '已忽略',
  }
  return map[status] || status
}

function scanStatusTagClass(status: string): string {
  const map: Record<string, string> = {
    pending: 'tag-skip', scanned: 'tag-info', classified: 'tag-primary',
    parsing: 'tag-warning', audited: 'tag-success', failed: 'tag-danger', ignored: 'tag-skip',
  }
  return map[status] || 'tag-skip'
}

function formatScanTime(iso: string): string {
  if (!iso) return '-'
  const d = new Date(iso)
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`
}

async function loadScanLogs(targetPage = 1) {
  scanLogLoading.value = true
  try {
    const res: any = await getScanLogs({
      status: scanLogFilterStatus.value || undefined,
      page: targetPage,
      page_size: scanLogPageSize,
    })
    scanLogs.value = res.items || []
    scanLogTotal.value = res.total || 0
    scanLogPage.value = res.page || targetPage
    scanLogTotalPages.value = res.total_pages || 1
  } catch {
    // 日志加载失败不影响主流程
  } finally {
    scanLogLoading.value = false
  }
}

function openClassifyModal(log: any) {
  classifyTarget.value = log
  classifyNewType.value = log.doc_type || '未分类'
  classifyModalVisible.value = true
}

async function submitClassify() {
  if (!classifyTarget.value) return
  classifySubmitting.value = true
  try {
    await updateScanClassification(classifyTarget.value.id, classifyNewType.value)
    classifyModalVisible.value = false
    toast?.success('分类已更新')
    await loadScanLogs(scanLogPage.value)
  } catch (e: any) {
    toast?.error('更新分类失败')
  } finally {
    classifySubmitting.value = false
  }
}

const loading = ref(false)

// 批量任务运行状态
const batchRunning = ref(false)
const batchLoading = ref(false)

/** 防抖锁：防止操作进行中重复触发 */
let batchActionLock = false

/** 启动批量处理任务（启动扫描循环 + 立即触发一次扫描） */
async function startBatchTask() {
  if (batchActionLock || batchLoading.value) return
  batchActionLock = true
  batchLoading.value = true
  try {
    await startScanner()
    batchRunning.value = true
    // 启动后立即触发一次扫描
    try {
      await triggerScan()
      await loadScanLogs(scanLogPage.value)
    } catch {
      // 触发扫描失败不影响启动状态
    }
    toast?.success('批量处理任务已启动')
  } catch (e: any) {
    const msg = e?.response?.data?.detail?.message || e?.response?.data?.detail || '启动失败，请检查权限或扫描配置'
    toast?.error(msg)
  } finally {
    batchLoading.value = false
    batchActionLock = false
  }
}

/** 停止批量处理任务 */
async function stopBatchTask() {
  if (batchActionLock || batchLoading.value) return
  batchActionLock = true
  batchLoading.value = true
  try {
    await stopScanner()
    batchRunning.value = false
    toast?.success('批量处理任务已停止')
  } catch (e: any) {
    const msg = e?.response?.data?.detail?.message || e?.response?.data?.detail || '停止失败，请检查权限'
    toast?.error(msg)
  } finally {
    batchLoading.value = false
    batchActionLock = false
  }
}

/**
 * HTML 转义：避免将后端/PDF 来源的字段拼接进 v-html 时发生 XSS
 */
function escapeHtml(value: unknown): string {
  const str = value == null ? '' : String(value)
  return str
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#39;')
}

/** 待办任务项点击：根据当前 tab 跳转对应详情页 */
function handleTaskClick(task: any) {
  if (activeTaskTab.value === 'processing') {
    // 待处理问题 → 跳转审核工作台，定位到该报告
    router.push(task.reportId ? `/audit?reportId=${task.reportId}` : '/issues')
  } else {
    // 待审核报告 → 跳转审核工作台
    if (task.reportId) router.push(`/audit?reportId=${task.reportId}`)
  }
}

/** "查看全部"按钮：跳转问题中心 */
function handleViewAll() {
  router.push('/issues')
}

async function loadDashboardData() {
  try {
    const [dashboardData, summaryData, reportsData, issuesData] = await Promise.allSettled([
      getDashboard(),
      getSummary(),
      listReports({ status: '待审核', page: 1, pageSize: 20 }),
      listIssues({ status: '待处理', page: 1, pageSize: 10 }),
    ])

    if (dashboardData.status === 'fulfilled') {
      const d = dashboardData.value
      kpiData.value.pendingReports = d.reports?.pending || 0

      const stageIcons: Record<string, string> = {
        file_read: '📥',
        file_sort: '📂',
        info_extract: '🔍',
        robot_audit: '🤖',
        result_review: '✅',
      }

      if (d.pipeline?.stages?.length) {
        pipelineStages.value = d.pipeline.stages.map((s: any) => ({
          icon: stageIcons[s.name] || '•',
          label: s.label,
          total: s.total,
          done: s.done,
          pct: s.pct,
          status: s.pct >= 100 ? 'completed' : s.status,
          sub: s.sub,
        }))
        if (d.pipeline.overview) {
          batchOverview.value = {
            todayBatches: d.pipeline.overview.today_batches ?? 0,
            processing: d.pipeline.overview.processing ?? 0,
            completed: d.pipeline.overview.completed ?? 0,
            paused: d.pipeline.overview.paused ?? 0,
          }
        }
      } else {
        const total = d.reports?.total || 0
        const auditing = d.reports?.auditing || 0
        const completed = d.reports?.completed || 0
        pipelineStages.value = [
          { icon: '📥', label: '文件读取', total, done: 0, pct: 0, status: 'pending', sub: '等待扫描' },
          { icon: '📂', label: '文件分拣', total, done: 0, pct: 0, status: 'pending', sub: '按基金类型归类' },
          { icon: '🔍', label: '信息提取', total, done: 0, pct: 0, status: 'pending', sub: '结构化入库' },
          { icon: '🤖', label: '审文审核', total, done: auditing + completed, pct: total ? Math.round(((auditing + completed) / total) * 100) : 0, status: total > 0 && auditing + completed >= total ? 'completed' : auditing > 0 ? 'current' : 'pending', sub: `审核中 ${auditing} 份` },
          { icon: '✅', label: '结果复核', total, done: completed, pct: total ? Math.round((completed / total) * 100) : 0, status: total > 0 && completed >= total ? 'completed' : completed > 0 ? 'current' : 'pending', sub: `待复核 ${d.reports?.pending_review ?? 0} 份` },
        ]
      }

      throughput.value = {
        today: d.reports?.completed || 0,
        avg: Math.round((d.reports?.completed || 0) * 0.8),
        peak: d.reports?.completed || 0,
      }

      // 使用后端返回的真实 delta 和 severity 分布
      if (d.deltas) {
        kpiData.value.pendingReportsDelta = d.deltas.pending_reports || 0
        kpiData.value.pendingIssuesDelta = d.deltas.issues_handled_today || 0
        kpiData.value.ruleHitRateDelta = d.deltas.rule_hit_rate || 0
      }
      if (d.pending_issues) {
        pendingIssueSeverity.value = {
          danger: d.pending_issues.danger || 0,
          warning: d.pending_issues.warning || 0,
          info: d.pending_issues.info || 0,
        }
      }
      // 处理量趋势（近12天每日审核完成数）
      if (d.throughput_trend && d.throughput_trend.length > 0) {
        throughputTrend.value = d.throughput_trend
      }
      // 信披窗口进度
      if (d.disclosure_progress !== undefined) {
        kpiData.value.disclosureProgress = d.disclosure_progress
      }
    }

    if (summaryData.status === 'fulfilled') {
      const s = summaryData.value
      kpiData.value.ruleHitRate = Math.round((1 - s.dangerRate) * 100)
    }

    if (reportsData.status === 'fulfilled' && reportsData.value.items) {
      pendingTasks.value = reportsData.value.items.map((r: any) => ({
        title: `${r.fund?.name || '未知基金'} - ${r.periodEnd} ${r.reportType}`,
        deadline: r.periodEnd,
        type: r.reportType,
        uploadTime: r.createdAt ? new Date(r.createdAt).toLocaleDateString('zh-CN') : '',
        badges: [] as { text: string; cls: string }[],
        reportId: r.id,
      }))
      kpiData.value.pendingReports = reportsData.value.total
    }

    if (issuesData.status === 'fulfilled') {
      kpiData.value.pendingIssues = issuesData.value.total

      // 存储"待处理问题"列表
      pendingIssuesList.value = issuesData.value.items.map((issue: any) => ({
        title: `${issue.sectionTitle || issue.section || '未知章节'} - ${issue.description?.slice(0, 40) || issue.title || ''}`,
        type: issue.severity === 'danger' ? '严重' : issue.severity === 'warning' ? '警告' : '提示',
        uploadTime: issue.createdAt ? new Date(issue.createdAt).toLocaleDateString('zh-CN') : '',
        severity: issue.severity,
        issueId: issue.id,
        reportId: issue.reportId,
      }))

      activityLogs.value = issuesData.value.items.slice(0, 5).map((issue: any) => {
        const now = new Date()
        const t = new Date(issue.createdAt || now)
        const timeStr = `${String(t.getHours()).padStart(2, '0')}:${String(t.getMinutes()).padStart(2, '0')}:${String(t.getSeconds()).padStart(2, '0')}`
        const dotColor = issue.severity === 'danger' ? 'var(--danger)' : issue.severity === 'warning' ? 'var(--warning)' : 'var(--primary)'
        const statusLabel = issue.severity === 'danger' ? '需复核' : issue.severity === 'warning' ? '需复核' : '已通过'
        const statusColor = issue.severity === 'danger' || issue.severity === 'warning' ? 'var(--warning)' : 'var(--success)'
        const safeTitle = escapeHtml(issue.sectionTitle || issue.section || '')
        return {
          time: timeStr,
          dotColor,
          html: `审文开始审核 <strong>${safeTitle}</strong> · <span style="color:${statusColor}">${statusLabel}</span>`,
          type: issue.severity === 'danger' ? 'warning' : 'info',
        }
      })
    }

    // 获取审文工作日记
    try {
      const diaryEntries = await getRobotDiary()
      robotDiary.value = diaryEntries.map(e => {
        const prev = robotDiary.value.find(d => d.time === e.time && d.content === e.content)
        return { ...e, expanded: prev?.expanded ?? false }
      })
    } catch {
      // 日记加载失败不影响主流程
    }

    // 获取扫描器运行状态
    try {
      const scannerStatus = await getScannerStatus()
      batchRunning.value = scannerStatus.running
    } catch {
      // 状态获取失败不影响主流程
    }

    // 获取扫描日志（保留当前页码，避免刷新重置分页）
    await loadScanLogs(scanLogPage.value)
  } catch (e) {
    console.error('加载仪表盘数据失败', e)
  }
}

// 自动刷新：每 5 秒静默刷新，页面不可见时跳过
let refreshTimer: ReturnType<typeof setInterval> | null = null
let refreshInFlight = false
const REFRESH_INTERVAL_MS = 5000

onMounted(async () => {
  loading.value = true
  try {
    await loadDashboardData()
  } finally {
    loading.value = false
  }

  refreshTimer = setInterval(async () => {
    if (refreshInFlight || document.hidden) return
    refreshInFlight = true
    try {
      await loadDashboardData()
    } catch (e) {
      console.error('刷新仪表盘数据失败', e)
    } finally {
      refreshInFlight = false
    }
  }, REFRESH_INTERVAL_MS)
})

onUnmounted(() => {
  if (refreshTimer) {
    clearInterval(refreshTimer)
    refreshTimer = null
  }
})

const userName = computed(() => appStore.currentUser?.displayName || '用户')
const nowHour = computed(() => new Date().getHours())
const greetText = computed(() => nowHour.value < 12 ? '早上好' : nowHour.value < 18 ? '下午好' : '晚上好')

/** 日记仅展示最新 5 条，超出时显示"更多"按钮 */
const visibleDiary = computed(() => robotDiary.value.slice(0, 5))
const hasMoreDiary = computed(() => robotDiary.value.length > 5)

// SVG吞吐图计算
const chartWidth = 320
const chartHeight = 60
const chartPadding = 4
function throughputPoints(): string {
  const data = throughputTrend.value
  if (data.length < 2) return ''
  const max = Math.max(...data, 1)
  const stepX = (chartWidth - chartPadding * 2) / (data.length - 1)
  return data.map((v, i) => {
    const x = chartPadding + i * stepX
    const y = chartHeight - chartPadding - (v / max) * (chartHeight - chartPadding * 2)
    return `${x},${y}`
  }).join(' ')
}

function throughputAreaPoints(): string {
  const pts = throughputPoints()
  if (!pts) return ''
  const data = throughputTrend.value
  const stepX = (chartWidth - chartPadding * 2) / (data.length - 1)
  const lastX = chartPadding + (data.length - 1) * stepX
  return `${chartPadding},${chartHeight} ${pts} ${lastX},${chartHeight}`
}
</script>

<template>
  <div class="dashboard-page">
    <!-- Robot Hero 问候区 -->
    <div class="robot-hero">
      <div class="r-big">🤖</div>
      <div class="r-content">
        <div class="r-title">{{ userName }}，{{ greetText }}！我是 <strong>审文</strong> · 定期报告审核数字员工</div>
        <div class="r-sub-text">
          截至 {{ nowHour }}:{{ String(new Date().getMinutes()).padStart(2, '0') }}，我今日已自动审核完成 <strong>{{ batchOverview.completed }} 份</strong>报告，当前正在处理
          <strong>{{ pendingTasks[0]?.title?.split(' - ')[0] || '—' }}</strong>。请您优先复核：
          <template v-if="pendingTasks.length > 0">
            <strong v-for="(t, i) in pendingTasks.slice(0, 2)" :key="i" :style="{ color: i === 0 ? 'var(--danger)' : 'var(--warning)' }">{{ t.title?.split(' - ')[0] }}（严重 {{ i === 0 ? pendingIssueSeverity.danger : pendingIssueSeverity.warning }}）</strong>
          </template>
        </div>
        <div class="r-chips">
          <span class="r-chip" @click="appStore?.toggleRobotChat?.()">💬 与审文对话</span>
          <span class="r-chip" @click="$router.push('/issues?severity=danger')">🚨 先看严重问题</span>
          <span class="r-chip" @click="$router.push('/analytics')">📝 生成今日简报</span>
          <span class="r-chip">⏳ 审文马上完工</span>
        </div>
      </div>
    </div>

    <!-- KPI 网格 -->
    <div class="kpi-grid">
      <div class="kpi-card">
        <div class="kpi-icon blue">📄</div>
        <div class="kpi-label">待审核报告</div>
        <div class="kpi-value">{{ kpiData.pendingReports }}</div>
        <div class="kpi-trend" :class="kpiData.pendingReportsDelta > 0 ? 'up' : 'down'">{{ kpiData.pendingReportsDelta >= 0 ? '↑' : '↓' }} 较昨日 {{ kpiData.pendingReportsDelta >= 0 ? '+' : '' }}{{ kpiData.pendingReportsDelta }}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-icon orange">⚠️</div>
        <div class="kpi-label">待处理问题</div>
        <div class="kpi-value">{{ kpiData.pendingIssues }}</div>
        <div class="kpi-trend down">↓ 今日已处理 {{ kpiData.pendingIssuesDelta }}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-icon green">📅</div>
        <div class="kpi-label">本披露窗口进度</div>
        <div class="kpi-value">{{ kpiData.disclosureProgress }}%</div>
        <div class="kpi-trend" style="color: var(--text-sub);">{{ kpiData.disclosureProgress > 0 ? `已过 ${kpiData.disclosureProgress}%` : '非披露窗口期' }}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-icon purple">🎯</div>
        <div class="kpi-label">规则命中率</div>
        <div class="kpi-value">{{ kpiData.ruleHitRate || '—' }}%</div>
        <div class="kpi-trend" :class="kpiData.ruleHitRateDelta >= 0 ? 'down' : 'up'">{{ kpiData.ruleHitRateDelta >= 0 ? '↑' : '↓' }} 环比 {{ kpiData.ruleHitRateDelta >= 0 ? '+' : '' }}{{ kpiData.ruleHitRateDelta }}%</div>
      </div>
    </div>

    <!-- 批量处理流程监控（全宽独立卡片） -->
    <div class="card pipeline-card" :class="{ 'pipeline-paused': !batchRunning }">
      <div class="card-header" style="flex-wrap: wrap; gap: 12px;">
        <div style="display: flex; align-items: center; gap: 10px; flex: 1; min-width: 240px;">
          <span class="card-title" style="margin: 0;">⚙️ 批量处理流程监控</span>
          <span class="robot-mini-tag">审文主持</span>
          <span style="font-size: 12px; color: var(--text-sub);">披露窗口集中处理实时状态</span>
        </div>
        <!-- 批次概览统计（在 header 内） -->
        <div class="pipeline-overview">
          <div class="pov-item">
            <span class="pov-dot" style="background: #3B82F6;"></span>
            <div><div class="pov-n">{{ batchOverview.todayBatches }}</div><div class="pov-l">今日批次</div></div>
          </div>
          <div class="pov-item">
            <span class="pov-dot pov-dot-pulse" style="background: #6366F1;"></span>
            <div><div class="pov-n">{{ batchOverview.processing }}</div><div class="pov-l">正在处理</div></div>
          </div>
          <div class="pov-item">
            <span class="pov-dot" style="background: #16A34A;"></span>
            <div><div class="pov-n">{{ batchOverview.completed }}</div><div class="pov-l">已完成</div></div>
          </div>
          <div class="pov-item">
            <span class="pov-dot" style="background: #F59E0B;"></span>
            <div><div class="pov-n">{{ batchOverview.paused }}</div><div class="pov-l">暂停</div></div>
          </div>
          <div class="pipeline-controls">
            <button class="btn btn-sm btn-primary" :disabled="batchRunning || batchLoading" @click="startBatchTask">▶ 任务启动</button>
            <button class="btn btn-sm" :disabled="!batchRunning || batchLoading" @click="stopBatchTask">⏹ 任务停止</button>
          </div>
        </div>
      </div>

      <!-- 5阶段流程主体（Grid + 轨道线） -->
      <div class="pipeline-body">
        <div class="pipeline-track"></div>
        <div
          v-for="(stage, i) in pipelineStages"
          :key="stage.label"
          class="p-node"
          :class="[stage.status === 'current' ? 'p-node-current' : '', stage.status === 'completed' ? 'p-node-done' : '']"
        >
          <div class="p-icon" :class="stage.status === 'current' ? 'p-robot' : stage.status === 'completed' ? 'p-green' : ''">
            {{ stage.icon }}
            <span v-if="stage.status === 'current'" class="p-pulse" :style="{ animationDelay: i * 0.3 + 's' }"></span>
          </div>
          <div class="p-name" :style="stage.status === 'current' ? 'color: var(--robot)' : stage.status === 'completed' ? 'color: var(--success)' : ''" :class="{ 'p-name-link': stage.label === '结果复核' }" :tabindex="stage.label === '结果复核' ? 0 : undefined" :role="stage.label === '结果复核' ? 'link' : undefined" :aria-label="stage.label === '结果复核' ? '前往报告中心' : undefined" @click="stage.label === '结果复核' && $router.push('/reports')" @keydown.enter="stage.label === '结果复核' && $router.push('/reports')">{{ stage.label }}{{ stage.label === '结果复核' ? ' →' : '' }}</div>
          <div class="p-progress">
            <div class="p-progress-fill" :class="stage.status === 'current' ? 'p-progress-robot' : stage.status === 'completed' ? 'p-progress-green' : ''" :style="{ width: stage.pct + '%' }"></div>
          </div>
          <div class="p-meta"><strong>{{ stage.done }}</strong> 份 · {{ stage.pct }}%</div>
          <div class="p-sub">{{ stage.sub }}</div>

        </div>
      </div>

      <!-- 底部双列：吞吐图 + 实时活动 -->
      <div class="pipeline-footer">
        <div class="pf-card">
          <div class="pf-head">
            <span>📊 近 12 天审核完成量</span>
            <strong style="color: var(--robot);">{{ throughput.today }} <small style="font-weight: 400; color: var(--text-sub);">份/今日</small></strong>
          </div>
          <svg width="100%" height="60" viewBox="0 0 320 60" preserveAspectRatio="none">
            <defs>
              <linearGradient id="pf-grad" x1="0" y1="0" x2="0" y2="1">
                <stop offset="0%" stop-color="#6366F1" stop-opacity="0.35" />
                <stop offset="100%" stop-color="#6366F1" stop-opacity="0" />
              </linearGradient>
            </defs>
            <polygon :points="throughputAreaPoints()" fill="url(#pf-grad)" />
            <polyline :points="throughputPoints()" fill="none" stroke="#6366F1" stroke-width="1.5" />
          </svg>
          <div class="pf-legend">
            <span>-11天</span><span>-7天</span><span>-3天</span><span>今天</span>
          </div>
        </div>
        <div class="pf-card">
          <div class="pf-head">
            <span>📝 实时活动</span>
            <span style="color: var(--text-sub); font-size: 11px;">每 3 秒刷新</span>
          </div>
          <div class="pf-log">
            <div v-if="activityLogs.length > 0">
              <div v-for="log in activityLogs" :key="log.time + log.html" class="pf-log-item">
                <span class="pf-time">{{ log.time }}</span>
                <span class="pf-dot" :style="{ background: log.dotColor }"></span>
                <span v-html="log.html"></span>
              </div>
            </div>
            <div v-else class="pf-log-item" style="color: var(--text-sub);">暂无活动记录</div>
          </div>
        </div>
      </div>
    </div>

    <!-- 下方双列布局 -->
    <div class="dashboard-grid">
      <!-- 左列：待办任务 -->
      <div>
        <div class="card" style="margin-bottom: 16px;">
          <div class="card-header">
            <span class="card-title">🚨 待办任务</span>
            <button class="btn btn-sm" @click="handleViewAll">查看全部</button>
          </div>
          <div class="tab-bar">
            <span class="tab-item" :class="{ active: activeTaskTab === 'pending' }" @click="activeTaskTab = 'pending'">待审核报告 ({{ pendingTasks.length }})</span>
            <span class="tab-item" :class="{ active: activeTaskTab === 'processing' }" @click="activeTaskTab = 'processing'">待处理问题 ({{ kpiData.pendingIssues }})</span>
          </div>
          <div class="task-list">
            <div v-if="currentTaskList.length > 0">
              <div v-for="task in currentTaskList" :key="task.title" class="task-item" tabindex="0" role="link" :aria-label="task.title" @click="handleTaskClick(task)" @keydown.enter="handleTaskClick(task)">
                <div class="task-info">
                  <div class="task-title">{{ task.title }}</div>
                  <div class="task-meta">{{ task.type }} · 上传 {{ task.uploadTime }}<template v-if="task.deadline"> · 截止 {{ task.deadline }}</template></div>
                </div>
                <div class="task-badges">
                  <span v-if="task.severity === 'danger'" class="tag tag-danger">严重</span>
                  <span v-else-if="task.severity === 'warning'" class="tag tag-warning">警告</span>
                  <span v-else-if="task.severity === 'info'" class="tag tag-info">提示</span>
                  <template v-else>
                    <span class="tag tag-danger" v-if="pendingIssueSeverity.danger > 0">严重 {{ pendingIssueSeverity.danger }}</span>
                    <span class="tag tag-warning" v-if="pendingIssueSeverity.warning > 0">警告 {{ pendingIssueSeverity.warning }}</span>
                    <span class="tag tag-info" v-if="pendingIssueSeverity.info > 0">提示 {{ pendingIssueSeverity.info }}</span>
                  </template>
                </div>
              </div>
            </div>
            <div v-else class="task-item">
              <div class="task-info">
                <div class="task-title" style="color: var(--text-sub);">暂无待办任务</div>
              </div>
            </div>
          </div>
        </div>

        <!-- 任务日志 -->
        <div class="card">
          <div class="card-header">
            <span class="card-title">📋 任务日志</span>
            <select v-model="scanLogFilterStatus" class="scan-log-filter" @change="loadScanLogs(1)">
              <option value="">全部状态</option>
              <option value="pending">待处理</option>
              <option value="scanned">已扫描</option>
              <option value="classified">已分类</option>
              <option value="audited">已审核</option>
              <option value="failed">失败</option>
            </select>
          </div>
          <div v-if="scanLogLoading" style="padding: 12px; font-size: 13px; color: var(--text-sub);">加载中…</div>
          <div v-else-if="scanLogs.length === 0" style="padding: 12px; font-size: 13px; color: var(--text-sub);">暂无扫描日志</div>
          <div v-else class="scan-log-list">
            <div v-for="log in scanLogs" :key="log.id" class="scan-log-item">
              <div class="scan-log-main">
                <span class="scan-log-name" :title="log.file_path">{{ log.file_name }}</span>
                <span v-if="log.doc_type" class="tag tag-info" style="font-size: 11px;">{{ log.doc_type }}</span>
                <span v-else class="tag tag-skip" style="font-size: 11px;">未分类</span>
                <span class="tag" :class="scanStatusTagClass(log.status)" style="font-size: 11px;">{{ scanStatusText(log.status) }}</span>
              </div>
              <div class="scan-log-meta">
                <span>{{ formatScanTime(log.created_at) }}</span>
                <button class="btn btn-sm" style="font-size: 11px; padding: 1px 6px;" @click="openClassifyModal(log)">纠正</button>
              </div>
            </div>
          </div>
          <div v-if="scanLogTotalPages > 1" class="scan-log-pager">
            <button class="btn btn-sm" :disabled="scanLogPage <= 1" @click="loadScanLogs(scanLogPage - 1)">上一页</button>
            <span class="scan-log-page-info">{{ scanLogPage }} / {{ scanLogTotalPages }}</span>
            <button class="btn btn-sm" :disabled="scanLogPage >= scanLogTotalPages" @click="loadScanLogs(scanLogPage + 1)">下一页</button>
          </div>
        </div>
      </div>

      <!-- 右侧栏 -->
      <div class="dashboard-sidebar">
        <!-- 数据源状态 -->
        <div class="card" style="margin-bottom: 16px;">
          <div class="card-header">
            <span class="card-title">🔌 数据源状态</span>
          </div>
          <div class="ds-list">
            <div v-for="ds in dataSources" :key="ds.name" class="ds-item">
              <span class="status-dot" :class="ds.status === 'normal' ? 'success' : 'warning'"></span>
              <span class="ds-name">{{ ds.name }}</span>
              <span class="ds-status" :class="{ delayed: ds.status === 'delayed' }">{{ ds.statusText }}</span>
            </div>
          </div>
        </div>

        <!-- 审文工作日记 -->
        <div class="card">
          <div class="card-header">
            <span class="card-title">📓 审文的工作日记</span>
            <span class="robot-mini-tag">实时</span>
          </div>
          <div class="diary-list">
            <div v-for="entry in visibleDiary" :key="entry.time" class="diary-item">
              <div class="diary-header" @click="entry.expanded = !entry.expanded">
                <div class="diary-time">🕚 {{ entry.time }}</div>
                <button class="diary-toggle" :class="{ expanded: entry.expanded }">💭 思维链</button>
              </div>
              <div class="diary-content" v-html="renderDiaryContent(entry.content)"></div>
              <div v-if="entry.expanded && entry.thinking" class="diary-thinking">
                {{ entry.thinking }}
              </div>
            </div>
          </div>
          <div v-if="hasMoreDiary" class="diary-more">
            <button class="btn btn-sm" @click="$router.push('/robot-diary')">更多 →</button>
          </div>
        </div>
      </div>
    </div>

    <!-- 纠正文档分类弹窗 -->
    <div v-if="classifyModalVisible" class="modal-overlay active" @click.self="classifyModalVisible = false">
      <div class="modal" style="width: 400px">
        <div class="modal-header">
          <h3>纠正文档分类</h3>
          <span style="cursor: pointer; color: var(--text-sub);" @click="classifyModalVisible = false">✕</span>
        </div>
        <div class="modal-body">
          <div class="form-row">
            <label class="form-label">文件名</label>
            <div style="font-size: 13px; padding: 6px 0;">{{ classifyTarget?.file_name }}</div>
          </div>
          <div class="form-row">
            <label class="form-label">当前分类</label>
            <div style="font-size: 13px; padding: 6px 0;">{{ classifyTarget?.doc_type || '未分类' }}</div>
          </div>
          <div class="form-row">
            <label class="form-label">新分类</label>
            <select v-model="classifyNewType" class="form-select">
              <option value="合同">合同</option>
              <option value="招募说明书">招募说明书</option>
              <option value="定期报告">定期报告</option>
              <option value="合规检查表">合规检查表</option>
              <option value="未分类">未分类</option>
            </select>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="classifyModalVisible = false">取消</button>
          <button class="btn btn-primary" @click="submitClassify" :disabled="classifySubmitting">
            {{ classifySubmitting ? '保存中…' : '保存' }}
          </button>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.dashboard-grid {
  display: grid;
  grid-template-columns: 2fr 1fr;
  gap: 16px;
}

.dashboard-sidebar {
  display: flex;
  flex-direction: column;
  gap: 0;
}

/* Robot Hero 内容区 */
.r-content {
  flex: 1;
  position: relative;
  z-index: 1;
}

/* robot-mini-tag 徽章 */
.robot-mini-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border-radius: 10px;
  background: linear-gradient(135deg, #EEF2FF, #ECFEFF);
  border: 1px solid #C7D2FE;
  color: var(--robot);
  font-size: 11px;
  font-weight: 500;
}

.robot-mini-tag::before {
  content: "🤖";
  font-size: 11px;
}

/* ===== 批量处理流程 ===== */
.pipeline-card {
  margin-bottom: 16px;
}

/* 停止状态下暂停所有流程动画 */
.pipeline-paused .p-icon.p-robot {
  animation: none;
}

.pipeline-paused .p-pulse {
  animation: none;
  opacity: 0.4;
}

.pipeline-paused .p-progress-fill {
  animation: none;
}

.pipeline-paused .pov-dot-pulse {
  animation: none;
}

.pipeline-overview {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
}

.pipeline-controls {
  display: flex;
  flex-direction: column;
  gap: 8px;
  padding: 0 4px;
}

.pov-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 6px 10px;
  background: #F8FAFC;
  border: 1px solid var(--border);
  border-radius: 8px;
}

.pov-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  flex-shrink: 0;
}

.pov-dot-pulse {
  animation: pov-pulse 1.5s infinite;
}

.pov-n {
  font-size: 16px;
  font-weight: 700;
  color: var(--text-main);
  line-height: 1;
}

.pov-l {
  font-size: 11px;
  color: var(--text-sub);
  margin-top: 2px;
}

/* 流程主体 Grid */
.pipeline-body {
  position: relative;
  display: grid;
  grid-template-columns: repeat(5, 1fr);
  gap: 0;
  padding: 28px 12px 24px;
  background: linear-gradient(180deg, #F8FAFC 0%, #FFFFFF 100%);
  border-top: 1px solid var(--border);
  border-bottom: 1px solid var(--border);
}

.pipeline-track {
  position: absolute;
  left: 10%;
  right: 10%;
  top: 58px;
  height: 2px;
  background: linear-gradient(90deg, #3B82F6 0%, #6366F1 70%, #CBD5E1 100%);
  border-radius: 2px;
  z-index: 0;
}

.p-node {
  position: relative;
  display: flex;
  flex-direction: column;
  align-items: center;
  gap: 4px;
  z-index: 1;
}

.p-icon {
  width: 56px;
  height: 56px;
  border-radius: 50%;
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 22px;
  background: #DBEAFE;
  border: 2px solid #3B82F6;
  position: relative;
  box-shadow: 0 4px 12px rgba(59, 130, 246, 0.15);
}

.p-icon.p-green {
  background: #DCFCE7;
  border-color: var(--success);
  box-shadow: 0 4px 12px rgba(22, 163, 74, 0.18);
}

.p-icon.p-robot {
  background: linear-gradient(135deg, #EEF2FF, #ECFEFF);
  border-color: var(--robot);
  animation: node-breath 2s ease-in-out infinite;
}

.p-pulse {
  position: absolute;
  top: -2px;
  right: -2px;
  width: 14px;
  height: 14px;
  border-radius: 50%;
  background: #10B981;
  border: 2px solid white;
  animation: p-pulse 1.5s ease-in-out infinite;
}

.p-node-done {
  cursor: pointer;
}

.p-node-done:hover {
  transform: scale(1.06);
}

.p-name {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-sub);
}

.p-name-link {
  cursor: pointer;
  color: var(--primary);
  transition: color 0.15s;
}

.p-name-link:hover {
  color: #4F46E5;
  text-decoration: underline;
}

.p-progress {
  width: 110px;
  height: 5px;
  background: var(--border);
  border-radius: 3px;
  overflow: hidden;
}

.p-progress-fill {
  height: 100%;
  background: var(--primary);
  border-radius: 3px;
  transition: width 0.5s ease;
  animation: progressMove 2s ease-in-out infinite;
}

.p-progress-green {
  background: var(--success);
  animation: none;
}

.p-progress-robot {
  background: var(--robot);
}

.p-meta {
  font-size: 11px;
  color: var(--text-sub);
}

.p-meta strong {
  color: var(--text-main);
}

.p-sub {
  font-size: 10px;
  color: var(--text-sub);
}

/* 底部双列 */
.pipeline-footer {
  display: grid;
  grid-template-columns: 1fr 1.2fr;
  gap: 0;
  border-top: 1px solid var(--border);
}

.pf-card {
  padding: 12px;
}

.pf-card:first-child {
  border-right: 1px solid var(--border);
}

.pf-head {
  display: flex;
  justify-content: space-between;
  align-items: center;
  margin-bottom: 6px;
  font-size: 12px;
  color: var(--text-sub);
}

.pf-legend {
  display: flex;
  justify-content: space-between;
  font-size: 10px;
  color: var(--text-sub);
  margin-top: 2px;
}

.pf-log {
  max-height: 120px;
  overflow-y: auto;
}

.pf-log-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 0;
  font-size: 12px;
  color: var(--text-sub);
  line-height: 1.6;
}

.pf-log-item strong {
  color: var(--text-main);
}

.pf-time {
  font-family: 'SF Mono', 'Menlo', monospace;
  font-size: 10px;
  color: var(--text-sub);
  min-width: 56px;
  flex-shrink: 0;
}

.pf-dot {
  width: 6px;
  height: 6px;
  border-radius: 50%;
  flex-shrink: 0;
}

/* ===== 待办任务 ===== */
.task-badges {
  display: flex;
  gap: 4px;
  flex-shrink: 0;
}

.task-badges .tag {
  font-size: 11px;
  padding: 1px 6px;
  white-space: nowrap;
}

/* ===== 任务日志 ===== */
.scan-log-filter {
  padding: 3px 8px;
  border: 1px solid var(--border);
  border-radius: 4px;
  font-size: 12px;
  background: var(--surface);
}

.scan-log-list {
  display: flex;
  flex-direction: column;
}

.scan-log-item {
  display: flex;
  justify-content: space-between;
  align-items: center;
  padding: 8px 0;
  border-bottom: 1px solid var(--border);
  font-size: 12px;
}

.scan-log-item:last-child {
  border-bottom: none;
}

.scan-log-main {
  display: flex;
  align-items: center;
  gap: 6px;
  flex: 1;
  min-width: 0;
}

.scan-log-name {
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  color: var(--text-main);
  font-weight: 500;
  max-width: 200px;
}

.scan-log-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  color: var(--text-sub);
  font-size: 11px;
  flex-shrink: 0;
}

.scan-log-pager {
  display: flex;
  justify-content: center;
  align-items: center;
  gap: 10px;
  margin-top: 10px;
}

.scan-log-page-info {
  font-size: 12px;
  color: var(--text-sub);
}

/* ===== 纠正分类弹窗 ===== */
.form-row {
  margin-bottom: 14px;
}

.form-label {
  display: block;
  margin-bottom: 6px;
  font-weight: 500;
  font-size: 13px;
}

.form-select {
  width: 100%;
  padding: 6px 10px;
  border: 1px solid var(--border);
  border-radius: 4px;
  font-size: 13px;
  background: var(--surface);
}

/* ===== 数据源状态 ===== */
.ds-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.ds-item {
  display: flex;
  align-items: center;
  gap: 8px;
  font-size: 12px;
}

.ds-name {
  flex: 1;
}

.ds-status {
  font-size: 11px;
  color: var(--text-sub);
}

.ds-status.delayed {
  color: var(--warning);
  font-weight: 600;
}

/* ===== 审文工作日记 ===== */
.diary-list {
  display: flex;
  flex-direction: column;
  gap: 0;
  font-size: 12px;
  color: var(--text-sub);
  line-height: 2;
}

.diary-item {
  padding-bottom: 8px;
  border-bottom: 1px solid var(--border);
}

.diary-item:last-child {
  border-bottom: none;
  padding-bottom: 0;
}

.diary-header {
  display: flex;
  align-items: center;
  justify-content: space-between;
  cursor: pointer;
}

.diary-time {
  font-size: 11px;
  font-weight: 600;
  color: var(--text-sub);
}

.diary-toggle {
  font-size: 10px;
  padding: 2px 6px;
  border: 1px solid var(--border);
  border-radius: 10px;
  background: var(--bg-base);
  cursor: pointer;
  color: var(--text-sub);
  transition: all 0.2s;
}

.diary-toggle:hover {
  border-color: var(--primary);
  color: var(--primary);
}

.diary-toggle.expanded {
  background: #EEF2FF;
  border-color: var(--primary);
  color: var(--primary);
}

.diary-content {
  font-size: 12px;
  color: var(--text-sub);
  line-height: 1.8;
  margin-top: 2px;
}

.diary-content :deep(.diary-highlight) {
  color: var(--text-main);
  font-weight: 600;
}

.diary-content :deep(.diary-highlight:last-child) {
  color: var(--warning);
}

.diary-thinking {
  margin-top: 4px;
  padding: 6px 10px;
  background: #F9FAFB;
  border: 1px dashed #E2E8F0;
  border-radius: 6px;
  font-size: 12px;
  font-style: italic;
  color: var(--text-sub);
  line-height: 1.7;
  animation: thinking-in 0.3s ease;
}

.diary-more {
  display: flex;
  justify-content: center;
  margin-top: 10px;
  padding-top: 8px;
  border-top: 1px solid var(--border);
}

/* ===== 动画 ===== */
@keyframes node-breath {
  0%, 100% { box-shadow: 0 0 0 0 rgba(99, 102, 241, 0.4); }
  50% { box-shadow: 0 0 0 10px rgba(99, 102, 241, 0); }
}

@keyframes p-pulse {
  0%, 100% { transform: scale(1); opacity: 1; }
  50% { transform: scale(1.3); opacity: 0.6; }
}

@keyframes pov-pulse {
  0%, 100% { opacity: 1; }
  50% { opacity: 0.4; }
}

@keyframes progressMove {
  0% { width: 20%; }
  50% { width: 80%; }
  100% { width: 20%; }
}

@keyframes thinking-in {
  from { opacity: 0; max-height: 0; }
  to { opacity: 1; max-height: 200px; }
}

@keyframes robot-breath {
  0%, 100% { box-shadow: 0 0 0 2px rgba(99, 102, 241, 0.2), 0 0 14px rgba(167, 139, 250, 0.55); }
  50% { box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.3), 0 0 22px rgba(167, 139, 250, 0.9); }
}
</style>
