<script setup lang="ts">
/**
 * 统计分析
 * 完整版：6个KPI + 审核趋势双线图 + 问题分布 + 人机PK + 雷达图 + 热力图 + 时间线 + 成本卡
 * 已对接真实 API
 */
import { ref, computed, onMounted, watch, inject } from 'vue'
import { getSummary, getTrend, getRulePerformance, getIssueDistribution, getRobotPerformance, getHeatmap, getCostSavings, getGrowthTimeline } from '@/api/analytics'
import type { TrendPoint, IssueSeverityStack } from '@/api/analytics'

/** 安全除法，避免除零产生 NaN */
function safeDivide(numerator: number, denominator: number, fallback: number = 0): number {
  return denominator === 0 ? fallback : numerator / denominator
}

const toast: any = inject('toast')

const timeRange = ref('30d')
const selectedQuarter = ref('')

/** 动态生成最近 8 个季度选项 */
const quarterOptions = computed(() => {
  const now = new Date()
  const options: string[] = []
  for (let i = 0; i < 8; i++) {
    const d = new Date(now.getFullYear(), now.getMonth() - i * 3, 1)
    const y = d.getFullYear()
    const q = Math.floor(d.getMonth() / 3) + 1
    options.push(`${y}Q${q}`)
  }
  // 去重
  return [...new Set(options)]
})

/** 格式化季度显示 */
function formatQuarter(q: string): string {
  if (!q) return '近30天'
  const match = q.match(/^(\d{4})Q([1-4])$/)
  if (!match) return q
  return `${match[1]} Q${match[2]}`
}
const loading = ref(false)

// KPI 数据 (6个) — 全部从 API 获取
const kpiData = ref({
  totalReports: 0,
  periodReports: 0,
  autoPassRate: 0,
  avgDuration: '0:00',
  dangerIntercept: 0,
  humanMachineConfirmRate: 0,
  savedHours: 0,
})

// KPI 环比 delta — 从 API 获取
const kpiDeltas = ref({
  reportsDeltaPct: 0,
  autoPassDeltaPp: 0,
  durationDeltaSec: 0,
  agreeDeltaPp: 0,
})

// 绩效评级 & 拦截率 & 等效分析师数
const perfRating = ref('-')
const interceptRate = ref(0)
const analystEquiv = ref(0)

// 趋势图数据
const trendData = ref<TrendPoint[]>([])

const trendDaysMap: Record<string, number> = { '7d': 7, '30d': 30, '90d': 90 }

const trendMax = computed(() =>
  Math.max(1, ...trendData.value.map(d => Math.max(d.count, d.autoPass))),
)

function trendY(val: number): number {
  return 190 - (val / trendMax.value) * 170
}

function trendX(index: number): number {
  return 50 + index * (440 / Math.max(trendData.value.length - 1, 1))
}

// 问题严重度按类型堆叠数据 — 从 API 获取
const stackedData = ref<IssueSeverityStack[]>([])

// Top规则
const topRules = ref<any[]>([])

// 雷达图数据
const radarData = ref([
  { label: '多源比对', value: 0 },
  { label: '文档内', value: 0 },
  { label: '跨期', value: 0 },
  { label: '跨文档', value: 0 },
  { label: '文字合规', value: 0 },
  { label: '表述匹配', value: 0 },
])

// 热力图数据 (7天x24小时)
const heatmapData = ref<number[][]>([])
const weekDays = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

// 成长时间线（含系统动态）
const timeline = ref<any[]>([])

/** 时间线默认折叠，仅展示前 5 条 */
const timelineExpanded = ref(false)
const visibleTimeline = computed(() => {
  const all = timeline.value
  return timelineExpanded.value ? all : all.slice(0, 5)
})
const hasMoreTimeline = computed(() => timeline.value.length > 5)

// 成本节省数据
const costData = ref([
  { label: '累计节省', value: '0h', icon: '⏱️' },
  { label: '折合金额', value: '¥0万', icon: '💰' },
  { label: '交付提速', value: '↑0%', icon: '🚀' },
  { label: '非严重问题占比', value: '↓0%', icon: '📉' },
])

// AI 洞察文案
const aiInsight = ref('数据加载中…')

function heatColor(val: number): string {
  if (val === 0) return '#F3F4F6'
  if (val < 10) return '#DBEAFE'
  if (val < 20) return '#93C5FD'
  if (val < 30) return '#6366F1'
  return '#4338CA'
}

/** 格式化 delta 趋势标签 */
function formatDelta(value: number, suffix: string = ''): string {
  if (value === 0) return '-'
  const sign = value > 0 ? '↑' : '↓'
  return `${sign} ${Math.abs(value)}${suffix}`
}

/** 用时 delta：秒数减少为正向（绿色 down） */
function durationDeltaClass(sec: number): 'up' | 'down' {
  return sec >= 0 ? 'down' : 'up'
}

async function loadTrend() {
  const quarterParam = selectedQuarter.value || undefined
  const days = trendDaysMap[timeRange.value] ?? 30
  try {
    const res = await getTrend(days, quarterParam)
    trendData.value = res.data
  } catch (e) {
    console.error('加载趋势数据失败', e)
  }
}

/** 加载所有统计数据（支持季度筛选） */
async function loadData() {
  loading.value = true
  try {
    const quarterParam = selectedQuarter.value || undefined
    const [summaryRes, trendRes, perfRes, distRes, radarRes, heatmapRes, costRes, timelineRes] = await Promise.allSettled([
      getSummary(quarterParam ? { quarter: quarterParam } : undefined),
      getTrend(trendDaysMap[timeRange.value] ?? 30, quarterParam),
      getRulePerformance(),
      getIssueDistribution(),
      getRobotPerformance(),
      getHeatmap(),
      getCostSavings(),
      getGrowthTimeline(),
    ])

    // ---- KPI 数据 ----
    if (summaryRes.status === 'fulfilled') {
      const s = summaryRes.value
      kpiData.value.totalReports = s.totalReports
      kpiData.value.periodReports = s.periodReports
      kpiData.value.autoPassRate = s.autoPassRate
      kpiData.value.avgDuration = s.avgDuration
      kpiData.value.dangerIntercept = s.periodDangerHandled
      kpiData.value.humanMachineConfirmRate = s.humanMachineConfirmRate
      kpiData.value.savedHours = s.savedHours

      perfRating.value = s.perfRating
      interceptRate.value = s.interceptRate
      analystEquiv.value = s.analystEquiv

      kpiDeltas.value = {
        reportsDeltaPct: s.deltas.reportsDeltaPct,
        autoPassDeltaPp: s.deltas.autoPassDeltaPp,
        durationDeltaSec: s.deltas.durationDeltaSec,
        agreeDeltaPp: s.deltas.agreeDeltaPp,
      }
    }

    // ---- 趋势图 ----
    if (trendRes.status === 'fulfilled') {
      trendData.value = trendRes.value.data
    }

    // ---- 问题严重度按类型堆叠 ----
    if (distRes.status === 'fulfilled') {
      if (distRes.value.stackedBySource.length > 0) {
        stackedData.value = distRes.value.stackedBySource
      }
    }

    // ---- Top 规则 ----
    if (perfRes.status === 'fulfilled') {
      topRules.value = perfRes.value.topRules.map((r) => ({
        id: r.ruleCode || r.ruleId,
        name: r.ruleName || '未知规则',
        hits: r.hits,
      }))
    }

    // ---- 雷达图 ----
    if (radarRes.status === 'fulfilled') {
      radarData.value = radarRes.value.dimensions
    }

    // ---- 热力图 ----
    if (heatmapRes.status === 'fulfilled') {
      heatmapData.value = heatmapRes.value
    }

    // ---- 成本节省卡 ----
    if (costRes.status === 'fulfilled') {
      const c = costRes.value
      costData.value = [
        { label: '累计节省', value: `${c.savedHours.toLocaleString()}h`, icon: '⏱️' },
        { label: '折合金额', value: `¥${c.savedAmountWan}万`, icon: '💰' },
        { label: '交付提速', value: `↑${c.speedupPct}%`, icon: '🚀' },
        { label: '非严重问题占比', value: `${c.nonDangerRatioPct}%`, icon: '📉' },
      ]
    }

    // ---- 成长时间线 ----
    if (timelineRes.status === 'fulfilled') {
      timeline.value = timelineRes.value.events
    }

    // ---- AI 洞察文案（基于真实趋势数据生成）----
    generateInsight()

  } catch (e) {
    console.error('加载统计数据失败', e)
  } finally {
    loading.value = false
  }
}

onMounted(() => {
  loadData()
})

// 季度切换时重新加载数据
watch(selectedQuarter, () => {
  loadData()
})

watch(timeRange, () => {
  if (!selectedQuarter.value) {
    loadTrend()
  }
})

function onTimeRangeClick(range: string) {
  if (selectedQuarter.value) {
    toast?.info?.('季度模式下趋势按所选季度展示')
    return
  }
  timeRange.value = range
}

/** 基于趋势数据生成 AI 洞察文案 */
function generateInsight() {
  if (trendData.value.length < 2) {
    aiInsight.value = '数据积累中，暂无足够趋势信息。'
    return
  }
  const recent = trendData.value.slice(-7)
  const totalRecent = recent.reduce((s, d) => s + d.count, 0)
  const autoPassRecent = recent.reduce((s, d) => s + d.autoPass, 0)
  const avgRate = totalRecent > 0 ? Math.round(autoPassRecent / totalRecent * 100) : 0

  const prev = trendData.value.slice(-14, -7)
  const totalPrev = prev.reduce((s, d) => s + d.count, 0)
  const changePct = totalPrev > 0 ? Math.round((totalRecent - totalPrev) / totalPrev * 100) : 0

  const parts: string[] = []
  if (changePct !== 0) {
    parts.push(`近7天审核量环比${changePct > 0 ? '上升' : '下降'}${Math.abs(changePct)}%`)
  }
  parts.push(`自动通过率${avgRate}%`)
  if (avgRate >= 75) {
    parts.push('表现稳定')
  }
  // 检查周末审核量
  if (heatmapData.value.length > 0) {
    const weekendTotal = heatmapData.value.slice(5).flat().reduce((s, v) => s + v, 0)
    if (weekendTotal === 0) {
      parts.push('周末无审核活动，建议优化排程')
    }
  }
  aiInsight.value = parts.join('，') + '。'
}
</script>

<template>
  <div class="analytics-page">
    <!-- 审文绩效 Hero -->
    <div class="robot-hero">
      <div class="r-big">🤖</div>
      <div>
        <div class="r-title">审文绩效 · <strong>统计分析</strong></div>
        <div class="r-sub-text">
          累计审核 {{ kpiData.totalReports }} 份 | 自动通过率 {{ kpiData.autoPassRate }}% | 严重问题拦截 {{ kpiData.dangerIntercept }} 条 | 节省 {{ kpiData.savedHours }} 工时
        </div>
      </div>
      <div class="hero-right">
        <div class="perf-rating">
          <span class="rating-label">绩效评级</span>
          <span class="rating-value">{{ perfRating }}</span>
        </div>
        <select v-model="selectedQuarter" style="padding: 4px 10px; border: 1px solid var(--border); border-radius: 4px; font-size: 12px;">
          <option value="">近30天</option>
          <option v-for="q in quarterOptions" :key="q" :value="q">{{ formatQuarter(q) }}</option>
        </select>
        <button class="btn btn-sm btn-disabled" disabled title="开发中">📤 导出报表</button>
      </div>
    </div>

    <!-- 6个 KPI -->
    <div class="kpi-grid kpi-grid-6">
      <div class="kpi-card">
        <div class="kpi-label">📄 本周期审核</div>
        <div class="kpi-value">{{ kpiData.periodReports }}</div>
        <div class="kpi-trend" :class="kpiDeltas.reportsDeltaPct >= 0 ? 'up' : 'down'">{{ formatDelta(kpiDeltas.reportsDeltaPct, '%') }}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">✅ 自动通过率</div>
        <div class="kpi-value">{{ kpiData.autoPassRate }}%</div>
        <div class="kpi-trend" :class="kpiDeltas.autoPassDeltaPp >= 0 ? 'up' : 'down'">{{ formatDelta(kpiDeltas.autoPassDeltaPp, 'pp') }}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">⏱️ 平均审核用时</div>
        <div class="kpi-value">{{ kpiData.avgDuration }}</div>
        <div class="kpi-trend" :class="durationDeltaClass(kpiDeltas.durationDeltaSec)">{{ formatDelta(kpiDeltas.durationDeltaSec, 's') }}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">🚨 严重问题拦截</div>
        <div class="kpi-value">{{ kpiData.dangerIntercept }}</div>
        <div class="kpi-trend up">拦截度 {{ interceptRate }}%</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">🤝 人工确认率</div>
        <div class="kpi-value">{{ kpiData.humanMachineConfirmRate }}%</div>
        <div class="kpi-sub">已处理问题中标记为「已确认」的比例</div>
        <div class="kpi-trend" :class="kpiDeltas.agreeDeltaPp >= 0 ? 'up' : 'down'">{{ formatDelta(kpiDeltas.agreeDeltaPp, 'pp') }}</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">⏰ 节省工时</div>
        <div class="kpi-value">{{ kpiData.savedHours }}h</div>
        <div class="kpi-trend up">≈{{ analystEquiv }}位分析师</div>
      </div>
    </div>

    <!-- 第一行图表：审核趋势 + 问题严重度 -->
    <div class="chart-grid">
      <div class="card chart-card">
        <div class="card-header">
          <span class="card-title">📈 审核量趋势</span>
          <div class="time-btns">
            <button
              v-for="t in ['7天','30天','90天']"
              :key="t"
              class="btn btn-sm"
              :class="{ 'btn-primary': timeRange === t.replace('天','d'), 'btn-disabled': !!selectedQuarter }"
              :disabled="!!selectedQuarter"
              @click="onTimeRangeClick(t.replace('天','d'))"
            >{{ t }}</button>
          </div>
        </div>
        <div class="chart-body">
          <div v-if="trendData.length > 0">
            <svg viewBox="0 0 500 200" class="trend-svg">
              <!-- 网格线 -->
              <line v-for="i in 5" :key="'g'+i" x1="40" :y1="10 + (i-1)*36" x2="490" :y2="10 + (i-1)*36" stroke="#E2E8F0" stroke-width="0.5" />
              <!-- 自动通过线 -->
              <polyline
                :points="trendData.map((d, i) => `${trendX(i)} ${trendY(d.autoPass)}`).join(' ')"
                fill="none" stroke="#10B981" stroke-width="1.5" stroke-dasharray="4 2"
              />
              <!-- 总审核量线 -->
              <polyline
                :points="trendData.map((d, i) => `${trendX(i)} ${trendY(d.count)}`).join(' ')"
                fill="none" stroke="#6366F1" stroke-width="2"
              />
              <circle v-for="(d, i) in trendData" :key="'a'+i" :cx="trendX(i)" :cy="trendY(d.count)" r="2.5" fill="#6366F1" />
              <text v-for="(d, i) in trendData.filter((_, idx) => idx % Math.max(Math.ceil(trendData.length / 6), 1) === 0)" :key="'x'+i" :x="trendX(trendData.indexOf(d))" y="198" text-anchor="middle" font-size="9" fill="#94A3B8">{{ d.date }}</text>
            </svg>
          </div>
          <div v-else style="text-align: center; padding: 60px; color: var(--text-sub);">暂无趋势数据</div>
          <div class="chart-legend">
            <span class="legend-item"><span class="legend-dot" style="background: #6366F1;"></span> 总审核量</span>
            <span class="legend-item"><span class="legend-dot" style="background: #10B981;"></span> 自动通过</span>
          </div>
          <div class="robot-thinking-note">
            <span class="rtn-icon">🤖</span>
            <span>{{ aiInsight }}</span>
          </div>
        </div>
      </div>

      <div class="card chart-card severity-card">
        <div class="card-header">
          <span class="card-title">📊 问题严重度按类型分布</span>
          <span class="severity-summary">共 {{ stackedData.reduce((s, i) => s + (i.danger || 0) + (i.warning || 0) + (i.info || 0), 0) }} 个问题</span>
        </div>
        <div class="chart-body severity-chart-body">
          <div class="stacked-chart">
            <div v-for="item in stackedData" :key="item.type" class="stacked-row">
              <span class="stacked-label">{{ item.type }}</span>
              <div class="stacked-bar-wrap">
                <div class="stacked-segment stacked-danger" :style="{ width: (safeDivide(item.danger, item.danger + item.warning + item.info) * 100) + '%' }">
                  <span class="segment-value" v-if="item.danger > 0">{{ item.danger }}</span>
                </div>
                <div class="stacked-segment stacked-warning" :style="{ width: (safeDivide(item.warning, item.danger + item.warning + item.info) * 100) + '%' }">
                  <span class="segment-value" v-if="item.warning > 0">{{ item.warning }}</span>
                </div>
                <div class="stacked-segment stacked-info" :style="{ width: (safeDivide(item.info, item.danger + item.warning + item.info) * 100) + '%' }">
                  <span class="segment-value" v-if="item.info > 0">{{ item.info }}</span>
                </div>
              </div>
              <span class="stacked-total">{{ item.danger + item.warning + item.info }}</span>
            </div>
          </div>
          <div class="severity-legend">
            <span class="legend-item"><span class="legend-dot" style="background: #EF4444;"></span> 严重</span>
            <span class="legend-item"><span class="legend-dot" style="background: #F59E0B;"></span> 警告</span>
            <span class="legend-item"><span class="legend-dot" style="background: #3B82F6;"></span> 提示</span>
          </div>
        </div>
      </div>
    </div>

    <!-- 第三行：雷达图 + 热力图 -->
    <div class="chart-grid">
      <div class="card chart-card">
        <div class="card-header">
          <span class="card-title">🕸️ 审文能力雷达图</span>
        </div>
        <div class="chart-body" style="display: flex; justify-content: center;">
          <svg viewBox="0 0 240 240" width="220" height="220">
            <!-- 六边形网格 -->
            <polygon v-for="level in [20, 40, 60, 80, 100]" :key="level"
              :points="radarData.map((_, i) => {
                const angle = (Math.PI * 2 * i / radarData.length) - Math.PI / 2
                const r = level * 0.9
                return `${120 + r * Math.cos(angle)},${120 + r * Math.sin(angle)}`
              }).join(' ')"
              fill="none" stroke="#E2E8F0" stroke-width="0.5"
            />
            <!-- 轴线 -->
            <line v-for="(_, i) in radarData" :key="'axis'+i" x1="120" y1="120"
              :x2="120 + 90 * Math.cos((Math.PI * 2 * i / radarData.length) - Math.PI / 2)"
              :y2="120 + 90 * Math.sin((Math.PI * 2 * i / radarData.length) - Math.PI / 2)"
              stroke="#E2E8F0" stroke-width="0.5"
            />
            <!-- 数据多边形 -->
            <polygon
              :points="radarData.map((d, i) => {
                const angle = (Math.PI * 2 * i / radarData.length) - Math.PI / 2
                const r = d.value * 0.9
                return `${120 + r * Math.cos(angle)},${120 + r * Math.sin(angle)}`
              }).join(' ')"
              fill="rgba(99, 102, 241, 0.15)" stroke="#6366F1" stroke-width="2"
            />
            <!-- 数据点 -->
            <circle v-for="(d, i) in radarData" :key="'rd'+i"
              :cx="120 + d.value * 0.9 * Math.cos((Math.PI * 2 * i / radarData.length) - Math.PI / 2)"
              :cy="120 + d.value * 0.9 * Math.sin((Math.PI * 2 * i / radarData.length) - Math.PI / 2)"
              r="3" fill="#6366F1"
            />
            <!-- 标签 -->
            <text v-for="(d, i) in radarData" :key="'rl'+i"
              :x="120 + 105 * Math.cos((Math.PI * 2 * i / radarData.length) - Math.PI / 2)"
              :y="120 + 105 * Math.sin((Math.PI * 2 * i / radarData.length) - Math.PI / 2)"
              text-anchor="middle" dominant-baseline="middle" font-size="10" fill="#475569"
            >{{ d.label }} {{ d.value }}</text>
          </svg>
        </div>
      </div>

      <div class="card chart-card">
        <div class="card-header">
          <span class="card-title">🔥 审文处理节奏热力图</span>
        </div>
        <div class="chart-body">
          <div class="heatmap">
            <div class="heatmap-header">
              <span v-for="h in [0,3,6,9,12,15,18,21]" :key="h" class="heatmap-hour">{{ h }}:00</span>
            </div>
            <div v-for="(row, d) in heatmapData" :key="d" class="heatmap-row">
              <span class="heatmap-day">{{ weekDays[d] }}</span>
              <div v-for="(val, h) in row" :key="h" class="heatmap-cell" :style="{ background: heatColor(val) }" :title="`${weekDays[d]} ${h}:00 - ${val} 份`"></div>
            </div>
          </div>
        </div>
      </div>
    </div>

    <!-- 第四行：Top规则排行 -->
    <div class="card chart-card" style="margin-top: 16px; height: auto;">
      <div class="card-header">
        <span class="card-title">🏆 Top 规则命中排行</span>
      </div>
      <div class="table-container">
        <table style="font-size: 12px;">
          <thead>
            <tr><th>排名</th><th>规则编号</th><th>规则名称</th><th>命中次数</th><th>命中柱状</th></tr>
          </thead>
          <tbody>
            <tr v-if="topRules.length === 0">
              <td colspan="5" style="text-align: center; color: var(--text-sub); padding: 20px;">暂无数据</td>
            </tr>
            <tr v-for="(rule, i) in topRules" :key="rule.id">
              <td><span class="rank-badge" :class="{ 'top3': i < 3 }">{{ i + 1 }}</span></td>
              <td><span class="tag tag-primary">{{ rule.id }}</span></td>
              <td>{{ rule.name }}</td>
              <td>{{ rule.hits }}</td>
              <td style="width: 120px;">
                <div class="mini-bar">
                  <div class="mini-bar-fill" :style="{ width: Math.min(100, rule.hits / Math.max(...topRules.map(r => r.hits), 1) * 100) + '%' }"></div>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 第五行：成长时间线 + 成本卡 -->
    <div class="chart-grid" style="margin-top: 16px;">
      <div class="card">
        <div class="card-header">
          <span class="card-title">📅 审文成长时间线</span>
          <span class="timeline-subtitle">系统动态 · 里程碑</span>
        </div>
        <div class="chart-body">
          <div class="timeline">
            <div v-for="(item, i) in visibleTimeline" :key="i" class="timeline-item">
              <div class="timeline-dot" :class="item.type === 'update' ? 'timeline-dot-update' : ''"></div>
              <div class="timeline-content">
                <div class="timeline-date">{{ item.date }}</div>
                <div class="timeline-event">
                  <span v-if="item.type === 'update'" class="timeline-type-tag">动态</span>
                  <span v-else class="timeline-type-tag timeline-type-milestone">里程碑</span>
                  {{ item.event }}
                </div>
              </div>
            </div>
          </div>
          <div v-if="hasMoreTimeline" class="timeline-more">
            <button class="btn btn-sm" @click="timelineExpanded = !timelineExpanded">
              {{ timelineExpanded ? '收起 ↑' : '更多 ↓' }}
            </button>
          </div>
        </div>
      </div>

      <div class="card">
        <div class="card-header">
          <span class="card-title">💰 节省人工成本</span>
        </div>
        <div class="chart-body">
          <div class="cost-grid">
            <div v-for="item in costData" :key="item.label" class="cost-card">
              <div class="cost-icon">{{ item.icon }}</div>
              <div class="cost-value">{{ item.value }}</div>
              <div class="cost-label">{{ item.label }}</div>
            </div>
          </div>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.kpi-grid-6 {
  display: grid;
  grid-template-columns: repeat(6, 1fr);
  gap: 12px;
  margin-bottom: 16px;
}

.kpi-trend {
  font-size: 11px;
  margin-top: 4px;
}

.kpi-sub {
  font-size: 10px;
  color: var(--text-sub);
  margin-top: 2px;
  line-height: 1.3;
}

.btn-disabled:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}

.kpi-trend.up { color: var(--danger); }
.kpi-trend.down { color: var(--success); }

.chart-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 16px;
  margin-bottom: 16px;
}

.chart-card {
  min-height: 280px;
}

.chart-body {
  padding: 8px 0;
}

.time-btns {
  display: flex;
  gap: 4px;
}

.trend-svg {
  width: 100%;
  height: 200px;
}

.chart-legend {
  display: flex;
  gap: 16px;
  justify-content: center;
  margin-top: 8px;
}

.legend-item {
  display: flex;
  align-items: center;
  gap: 4px;
  font-size: 12px;
  color: var(--text-sub);
}

.legend-dot {
  width: 10px;
  height: 10px;
  border-radius: 50%;
  display: inline-block;
}

.rank-badge {
  display: inline-flex;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  align-items: center;
  justify-content: center;
  font-size: 11px;
  font-weight: 600;
  background: var(--bg-base);
  color: var(--text-sub);
}

.rank-badge.top3 {
  background: #DBEAFE;
  color: var(--primary);
}

/* 基金类型表格 */
.fund-type-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12px;
}

.fund-type-table th, .fund-type-table td {
  padding: 8px 10px;
  text-align: center;
  border-bottom: 1px solid var(--border);
}

.fund-type-table th {
  background: var(--bg-base);
  font-weight: 600;
  color: var(--text-sub);
}

.fund-type-table td:first-child { text-align: left; }

.text-success { color: var(--success); font-weight: 600; }
.text-warning { color: var(--warning); font-weight: 600; }
.text-danger { color: var(--danger); font-weight: 600; }

/* 热力图 */
.heatmap {
  font-size: 10px;
}

.heatmap-header {
  display: flex;
  padding-left: 32px;
  gap: 1px;
  margin-bottom: 2px;
}

.heatmap-hour {
  flex: 3;
  text-align: center;
  color: var(--text-sub);
}

.heatmap-row {
  display: flex;
  align-items: center;
  gap: 1px;
  margin-bottom: 1px;
}

.heatmap-day {
  width: 30px;
  text-align: right;
  padding-right: 4px;
  color: var(--text-sub);
  flex-shrink: 0;
}

.heatmap-cell {
  flex: 1;
  height: 14px;
  border-radius: 2px;
  min-width: 8px;
}

/* 时间线 */
.timeline {
  position: relative;
  padding-left: 20px;
}

.timeline::before {
  content: '';
  position: absolute;
  left: 6px;
  top: 0;
  bottom: 0;
  width: 2px;
  background: var(--border);
}

.timeline-item {
  position: relative;
  padding-bottom: 16px;
  padding-left: 16px;
}

.timeline-dot {
  position: absolute;
  left: -18px;
  top: 4px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #6366F1;
  border: 2px solid white;
  box-shadow: 0 0 0 2px #C7D2FE;
}

.timeline-date {
  font-size: 12px;
  font-weight: 600;
  color: var(--primary);
  margin-bottom: 2px;
}

.timeline-event {
  font-size: 13px;
  color: var(--text-main);
}

.timeline-dot-update {
  background: #10B981;
  box-shadow: 0 0 0 2px #A7F3D0;
}

.timeline-type-tag {
  display: inline-block;
  font-size: 10px;
  font-weight: 500;
  padding: 0 5px;
  border-radius: 3px;
  margin-right: 4px;
  vertical-align: middle;
  background: #ECFDF5;
  color: #059669;
}

.timeline-type-milestone {
  background: #EEF2FF;
  color: #6366F1;
}

.timeline-subtitle {
  font-size: 11px;
  color: var(--text-sub);
  font-weight: 400;
}

.timeline-more {
  display: flex;
  justify-content: center;
  margin-top: 12px;
  padding-top: 8px;
  border-top: 1px solid var(--border);
}

/* 成本卡 */
.cost-grid {
  display: grid;
  grid-template-columns: repeat(2, 1fr);
  gap: 12px;
}

.cost-card {
  background: var(--bg-base);
  border-radius: 8px;
  padding: 16px;
  text-align: center;
}

.cost-icon {
  font-size: 24px;
  margin-bottom: 6px;
}

.cost-value {
  font-size: 22px;
  font-weight: 700;
  color: var(--primary);
}

.cost-label {
  font-size: 12px;
  color: var(--text-sub);
  margin-top: 4px;
}

/* 堆叠条图 */
.stacked-chart {
  display: flex;
  flex-direction: column;
  gap: 12px;
  padding: 2px 0;
}

.stacked-row {
  display: flex;
  align-items: center;
  gap: 8px;
}

.stacked-label {
  width: 64px;
  font-size: 12px;
  text-align: right;
  flex-shrink: 0;
  color: var(--text-main);
  font-weight: 500;
}

.stacked-bar-wrap {
  flex: 1;
  display: flex;
  height: 24px;
  border-radius: 4px;
  overflow: hidden;
  background: var(--bg-base);
  box-shadow: inset 0 1px 2px rgba(0, 0, 0, 0.04);
}

.stacked-segment {
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 600;
  color: white;
  min-width: 20px;
  transition: width 0.3s ease;
}

.segment-value {
  font-size: 11px;
  line-height: 1;
  text-shadow: 0 1px 2px rgba(0, 0, 0, 0.15);
}

.stacked-danger { background: #EF4444; }
.stacked-warning { background: #F59E0B; }
.stacked-info { background: #3B82F6; }

.stacked-total {
  font-size: 12px;
  font-weight: 700;
  color: var(--text-main);
  min-width: 28px;
  text-align: right;
}

/* 严重度分布卡片专属样式 */
.severity-card {
  min-height: auto;
  display: flex;
  flex-direction: column;
}

.severity-chart-body {
  flex: 1;
  padding: 12px 16px 16px;
  display: flex;
  flex-direction: column;
  justify-content: center;
}

.severity-summary {
  font-size: 11px;
  color: var(--text-sub);
  font-weight: 400;
}

.severity-legend {
  display: flex;
  gap: 16px;
  justify-content: center;
  margin-top: 16px;
  padding-top: 12px;
  border-top: 1px solid var(--border);
}

/* 迷你柱状图 */
.mini-bar {
  height: 8px;
  background: var(--bg-base);
  border-radius: 4px;
  overflow: hidden;
}

.mini-bar-fill {
  height: 100%;
  background: linear-gradient(90deg, #6366F1, #A78BFA);
  border-radius: 4px;
  transition: width 0.3s;
}

/* Hero右侧 */
.hero-right {
  margin-left: auto;
  display: flex;
  align-items: center;
  gap: 12px;
}

.perf-rating {
  display: flex;
  flex-direction: column;
  align-items: center;
  padding: 6px 12px;
  background: linear-gradient(135deg, #EEF2FF, #F3E8FF);
  border-radius: 8px;
}

.rating-label {
  font-size: 10px;
  color: var(--text-sub);
}

.rating-value {
  font-size: 20px;
  font-weight: 800;
  color: #6366F1;
}

/* 审文思维注释 */
.robot-thinking-note {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin-top: 10px;
  padding: 8px 12px;
  background: #F8FAFC;
  border: 1px solid #E2E8F0;
  border-radius: 6px;
  font-size: 12px;
  color: var(--text-sub);
  line-height: 1.5;
}

.rtn-icon {
  flex-shrink: 0;
  font-size: 14px;
}

/* 响应式适配 */
@media (max-width: 1024px) {
  .chart-grid {
    grid-template-columns: 1fr;
  }

  .stacked-chart {
    gap: 14px;
  }

  .stacked-label {
    width: 64px;
    font-size: 12px;
  }

  .stacked-bar-wrap {
    height: 28px;
  }

  .severity-legend {
    gap: 16px;
    margin-top: 18px;
    padding-top: 12px;
  }
}

@media (max-width: 640px) {
  .stacked-row {
    gap: 8px;
  }

  .stacked-label {
    width: 56px;
    font-size: 11px;
  }

  .stacked-bar-wrap {
    height: 24px;
  }

  .stacked-segment {
    min-width: 22px;
  }

  .segment-value {
    font-size: 10px;
  }

  .stacked-total {
    font-size: 12px;
    min-width: 28px;
  }

  .severity-legend {
    gap: 12px;
    flex-wrap: wrap;
  }
}
</style>
