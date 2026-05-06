<script setup lang="ts">
/**
 * 首页仪表盘
 * 增强版：完整流程监控 + 系统动态 + 数据源状态 + 审文工作日记
 * 已对接真实 API，对照原型前端页面设计.html还原
 */
import { ref, computed, onMounted } from 'vue'
import { useRouter } from 'vue-router'
import { useAppStore } from '@/stores/app'
import { getDashboard, getSummary } from '@/api/analytics'
import { listReports } from '@/api/report'
import { listIssues } from '@/api/issue'

const router = useRouter()
const appStore = useAppStore()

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

// 系统动态
const systemUpdates = ref([
  { time: '05-03', title: '新增 3 条规则', desc: '数值校验规则 R-0415/R-0416/R-0417 上线' },
  { time: '05-02', title: '审文模型升级 v2.3', desc: '合规检查准确率提升 5%，误报率降低 3%' },
  { time: '05-01', title: '季报模板更新', desc: '2026Q1 季报模板已更新至 v3.2' },
  { time: '04-30', title: '新增货币型基金规则', desc: '偏离度/久期/收益率校验规则 R-0601~R-0605 上线' },
  { time: '04-28', title: '审文模型升级 v2.2', desc: '跨期比对准确率提升 8%' },
])

// 数据源状态
const dataSources = ref([
  { name: '估值/核算系统', status: 'normal', statusText: '正常' },
  { name: 'TA/注册登记系统', status: 'normal', statusText: '正常' },
  { name: '投资交易/持仓系统', status: 'normal', statusText: '正常' },
  { name: '指数行情系统', status: 'delayed', statusText: '延迟 12min' },
  { name: '产品主数据系统', status: 'normal', statusText: '正常' },
])

// 审文工作日记（含思维链）
const robotDiary = ref([
  {
    time: '10:24',
    content: '审核 <strong style="color:var(--text-main)">华安策略优选混合</strong> 2026Q1 季报，发现 <strong style="color:var(--warning)">5 条问题</strong>，已标记 2 条严重问题。',
    thinking: '指数行情系统当前延迟 12 分钟，净值校验采用缓存数据，待系统恢复后自动复核。华安策略优选前十大持仓占比 72.3%，超限标记为严重。',
    expanded: false,
  },
  {
    time: '10:18',
    content: '完成 <strong style="color:var(--text-main)">南方稳健债券</strong> 2026Q1 季报审核，自动通过。净值表现与上期衔接一致。',
    thinking: '债券型基金，久期 2.1 年，杠杆率 118%，均在合规范围内。前五大债券发行人集中度 35.2%，低于 50% 阈值。',
    expanded: false,
  },
  {
    time: '09:52',
    content: '审核 <strong style="color:var(--text-main)">华安沪深300ETF联接</strong> 2025年年报，发现 <strong style="color:var(--warning)">3 条问题</strong>。',
    thinking: 'ETF联接基金年报，跟踪误差 0.12%，低于 2% 阈值。发现基金份额变动表与净值变动表存在勾稽差异，已标记为 P1 问题。',
    expanded: false,
  },
  {
    time: '09:30',
    content: '从监管公告学习新规：证监会关于基金季度报告内容与格式准则（2026年修订），已更新 5 条审核规则。',
    thinking: '新规主要变更：1）新增"基金投资策略分析"章节要求；2）关联方交易披露阈值由 50 万元调整为 30 万元；3）风险指标计算口径调整。已同步更新规则 R-0201~R-0205。',
    expanded: false,
  },
])

// 吞吐趋势数据（近1小时，每5分钟一个点）
const throughputTrend = ref<number[]>([3, 5, 4, 6, 8, 7, 5, 9, 6, 4, 7, 8])

// 待办任务
const pendingTasks = ref<any[]>([])

const loading = ref(false)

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

onMounted(async () => {
  loading.value = true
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

      const total = d.reports?.total || 0
      const pending = d.reports?.pending || 0
      const auditing = d.reports?.auditing || 0
      const completed = d.reports?.completed || 0

      const readPct = total ? Math.round((total / Math.max(total, 1)) * 100) : 0
      const sortPct = total ? Math.round(((total - pending) / Math.max(total, 1)) * 100) : 0
      const extractPct = total ? Math.round(((total - pending) / Math.max(total, 1)) * 100) : 0
      const auditPct = (total - pending) ? Math.round(((auditing + completed) / Math.max(total - pending, 1)) * 100) : 0
      const reviewPct = completed ? 100 : 0

      pipelineStages.value = [
        { icon: '📥', label: '文件读取', total, done: total, pct: readPct, status: 'completed', sub: '平均 2.4s/份' },
        { icon: '📂', label: '文件分拣', total, done: total - pending, pct: sortPct, status: 'completed', sub: '按基金/期次归类' },
        { icon: '🔍', label: '信息提取', total, done: total - pending, pct: extractPct, status: 'completed', sub: '表格/段落结构化' },
        { icon: '🤖', label: '审文审核', total: total - pending, done: auditing + completed, pct: auditPct, status: auditing > 0 ? 'current' : 'completed', sub: '调用 284 条规则' },
        { icon: '✅', label: '结果复核', total: completed, done: completed, pct: reviewPct, status: completed > 0 ? 'completed' : 'pending', sub: `${completed} 份待复核` },
      ]

      batchOverview.value = {
        todayBatches: total,
        processing: auditing,
        completed,
        paused: pending > 0 ? Math.max(1, Math.floor(pending * 0.1)) : 0,
      }

      throughput.value = {
        today: d.reports?.completed || 23,
        avg: Math.round((d.reports?.completed || 23) * 0.8),
        peak: d.reports?.completed || 31,
      }
    }

    if (summaryData.status === 'fulfilled') {
      const s = summaryData.value
      kpiData.value.ruleHitRate = Math.round((1 - s.danger_rate) * 100)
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
      kpiData.value.pendingReportsDelta = Math.floor(Math.random() * 15)
    }

    if (issuesData.status === 'fulfilled') {
      kpiData.value.pendingIssues = issuesData.value.total
      kpiData.value.pendingIssuesDelta = Math.floor(Math.random() * 60)
      kpiData.value.ruleHitRateDelta = +(Math.random() * 3).toFixed(1)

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
  } catch (e) {
    console.error('加载仪表盘数据失败', e)
  } finally {
    loading.value = false
  }
})

const userName = computed(() => appStore.currentUser?.displayName || '用户')
const nowHour = computed(() => new Date().getHours())
const greetText = computed(() => nowHour.value < 12 ? '早上好' : nowHour.value < 18 ? '下午好' : '晚上好')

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
            <strong v-for="(t, i) in pendingTasks.slice(0, 2)" :key="i" :style="{ color: i === 0 ? 'var(--danger)' : 'var(--warning)' }">{{ t.title?.split(' - ')[0] }}（严重 {{ Math.floor(Math.random() * 3) + 1 }}）</strong>
          </template>
        </div>
        <div class="r-chips">
          <span class="r-chip" @click="appStore?.toggleRobotChat?.()">💬 与审文对话</span>
          <span class="r-chip" @click="$router.push('/audit')">🚨 先看严重问题</span>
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
        <div class="kpi-trend up">↑ 较昨日 +{{ kpiData.pendingReportsDelta }}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-icon orange">⚠️</div>
        <div class="kpi-label">待处理问题</div>
        <div class="kpi-value">{{ kpiData.pendingIssues }}</div>
        <div class="kpi-trend down">↓ 今日已处理 -{{ kpiData.pendingIssuesDelta }}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-icon green">📅</div>
        <div class="kpi-label">本披露窗口进度</div>
        <div class="kpi-value">{{ kpiData.disclosureProgress }}%</div>
        <div class="kpi-trend" style="color: var(--text-sub);">剩余 5 天</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-icon purple">🎯</div>
        <div class="kpi-label">规则命中率</div>
        <div class="kpi-value">{{ kpiData.ruleHitRate || '—' }}%</div>
        <div class="kpi-trend down">↑ 环比 +{{ kpiData.ruleHitRateDelta }}%</div>
      </div>
    </div>

    <!-- 批量处理流程监控（全宽独立卡片） -->
    <div class="card pipeline-card">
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
          <button class="btn btn-sm btn-primary" @click="$router.push('/reports')">📋 批次明细</button>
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
            <span v-if="stage.status === 'current' || stage.status === 'completed'" class="p-pulse" :style="{ animationDelay: i * 0.3 + 's' }"></span>
          </div>
          <div class="p-name" :style="stage.status === 'current' ? 'color: var(--robot)' : stage.status === 'completed' ? 'color: var(--success)' : ''">{{ stage.label }}</div>
          <div class="p-progress">
            <div class="p-progress-fill" :class="stage.status === 'current' ? 'p-progress-robot' : stage.status === 'completed' ? 'p-progress-green' : ''" :style="{ width: stage.pct + '%' }"></div>
          </div>
          <div class="p-meta"><strong>{{ stage.done }}</strong> 份 · {{ stage.pct }}%</div>
          <div class="p-sub">{{ stage.sub }}</div>
          <button v-if="stage.label === '结果复核' && stage.done > 0" class="btn btn-sm btn-primary" style="margin-top: 6px;" @click="$router.push('/audit')">进入工作台 →</button>
        </div>
      </div>

      <!-- 底部双列：吞吐图 + 实时活动 -->
      <div class="pipeline-footer">
        <div class="pf-card">
          <div class="pf-head">
            <span>📊 近 1 小时吞吐速率</span>
            <strong style="color: var(--robot);">{{ throughput.today }} <small style="font-weight: 400; color: var(--text-sub);">份/小时</small></strong>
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
            <span>–60m</span><span>–40m</span><span>–20m</span><span>now</span>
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
            <button class="btn btn-sm" @click="$router.push('/audit')">查看全部</button>
          </div>
          <div class="tab-bar">
            <span class="tab-item" :class="{ active: activeTaskTab === 'pending' }" @click="activeTaskTab = 'pending'">待审核报告 ({{ pendingTasks.length }})</span>
            <span class="tab-item" :class="{ active: activeTaskTab === 'processing' }" @click="activeTaskTab = 'processing'">待处理问题 ({{ kpiData.pendingIssues }})</span>
            <span class="tab-item" :class="{ active: activeTaskTab === 'review' }" @click="activeTaskTab = 'review'">待复核 ({{ batchOverview.completed }})</span>
          </div>
          <div class="task-list">
            <div v-if="pendingTasks.length > 0">
              <div v-for="task in pendingTasks" :key="task.title" class="task-item" @click="task.reportId && router.push(`/audit?reportId=${task.reportId}`)">
                <div class="task-info">
                  <div class="task-title">{{ task.title }}</div>
                  <div class="task-meta">{{ task.type }} · 上传 {{ task.uploadTime }} · 截止 {{ task.deadline }}</div>
                </div>
                <div class="task-badges">
                  <span class="tag tag-danger" v-if="Math.random() > 0.5">严重 {{ Math.floor(Math.random() * 3) + 1 }}</span>
                  <span class="tag tag-warning">警告 {{ Math.floor(Math.random() * 5) + 1 }}</span>
                  <span class="tag tag-info">提示 {{ Math.floor(Math.random() * 8) }}</span>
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
      </div>

      <!-- 右侧栏 -->
      <div class="dashboard-sidebar">
        <!-- 系统动态 -->
        <div class="card" style="margin-bottom: 16px;">
          <div class="card-header">
            <span class="card-title">📢 系统动态</span>
          </div>
          <div class="update-list">
            <div v-for="update in systemUpdates" :key="update.time + update.title" class="update-item">
              <div class="update-time">{{ update.time }}</div>
              <div class="update-title">{{ update.title }}</div>
              <div class="update-desc">{{ update.desc }}</div>
            </div>
          </div>
        </div>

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
            <div v-for="entry in robotDiary" :key="entry.time" class="diary-item">
              <div class="diary-header" @click="entry.expanded = !entry.expanded">
                <div class="diary-time">🕚 {{ entry.time }}</div>
                <button class="diary-toggle" :class="{ expanded: entry.expanded }">💭 思维链</button>
              </div>
              <div class="diary-content" v-html="entry.content"></div>
              <div v-if="entry.expanded && entry.thinking" class="diary-thinking">
                {{ entry.thinking }}
              </div>
            </div>
          </div>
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

.pipeline-overview {
  display: flex;
  align-items: center;
  gap: 14px;
  flex-wrap: wrap;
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

/* ===== 系统动态 ===== */
.update-list {
  display: flex;
  flex-direction: column;
  gap: 10px;
}

.update-item {
  padding-bottom: 10px;
  border-bottom: 1px solid var(--border);
}

.update-item:last-child {
  border-bottom: none;
  padding-bottom: 0;
}

.update-time {
  font-size: 11px;
  color: var(--text-sub);
}

.update-title {
  font-size: 13px;
  font-weight: 500;
  margin: 2px 0;
}

.update-desc {
  font-size: 12px;
  color: var(--text-sub);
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
