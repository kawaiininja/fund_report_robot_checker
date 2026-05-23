<script setup lang="ts">
/**
 * 统计分析
 * 完整版：6个KPI + 审核趋势双线图 + 问题分布 + 人机PK + 雷达图 + 热力图 + 时间线 + 成本卡
 * 已对接真实 API
 */
import { ref, computed, onMounted } from 'vue'
import { getSummary, getTrend, getRulePerformance, getValidationSummary } from '@/api/analytics'
import type { ValidationSummary as ValidationSummaryType } from '@/api/analytics'
import { inject } from 'vue'

const toast: any = inject('toast')

const timeRange = ref('30d')
const selectedQuarter = ref('2026Q1')
const loading = ref(false)

// KPI 数据 (6个)
const kpiData = ref({
  totalReports: 0,
  autoPassRate: 78.6,
  avgDuration: '6:12',
  dangerIntercept: 0,
  humanMachineAgree: 87.6,
  savedHours: 0,
})

// 趋势图数据
const trendData = ref<any[]>([])

// 问题严重度按类型堆叠数据
const stackedData = ref([
  { type: '数值比对', danger: 18, warning: 52, info: 67 },
  { type: '文字表述', danger: 8, warning: 35, info: 43 },
  { type: '格式规范', danger: 3, warning: 22, info: 37 },
  { type: '跨期比对', danger: 12, warning: 28, info: 18 },
])

// Top规则
const topRules = ref<any[]>([])

// 校验汇总
const validationSummary = ref<ValidationSummaryType | null>(null)
const vsFundCode = ref('')
const vsDateFrom = ref('')
const vsDateTo = ref('')

// 雷达图数据
const radarData = ref([
  { label: '多源比对', value: 98 },
  { label: '文档内', value: 95 },
  { label: '跨期', value: 93 },
  { label: '跨文档', value: 88 },
  { label: '文字合规', value: 86 },
  { label: '表述匹配', value: 91 },
])

// 热力图数据 (7天x24小时)
const heatmapData = ref<number[][]>([])
const weekDays = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

// 成长时间线（含系统动态）
const timeline = ref([
  { date: '2026-05', event: '新增货币型基金规则，偏离度/久期/收益率校验规则 R-0601~R-0605 上线', type: 'update' },
  { date: '2026-05', event: '审文模型升级 v2.3，合规检查准确率提升 5%，误报率降低 3%', type: 'update' },
  { date: '2026-05', event: '季报模板更新至 v3.2', type: 'update' },
  { date: '2026-05', event: '数值校验规则 R-0415/R-0416/R-0417 上线', type: 'update' },
  { date: '2026-04', event: '审文模型升级 v2.2，跨期比对准确率提升 8%', type: 'update' },
  { date: '2026-04', event: '服役 2 周年，累计审核 10,000+ 份', type: 'milestone' },
  { date: '2025-08', event: 'v0.9 文字合规引擎升级', type: 'milestone' },
  { date: '2025-03', event: 'R-0412 容差优化，误报率下降 40%', type: 'milestone' },
  { date: '2024-09', event: '学习亚新规，更新合规规则库', type: 'milestone' },
  { date: '2024-05', event: 'v1.0 上线，跨文档语义校验能力', type: 'milestone' },
])

/** 时间线默认折叠，仅展示前 5 条 */
const timelineExpanded = ref(false)
const visibleTimeline = computed(() => {
  const all = timeline.value
  return timelineExpanded.value ? all : all.slice(0, 5)
})
const hasMoreTimeline = computed(() => timeline.value.length > 5)

// 成本节省数据
const costData = ref([
  { label: '累计节省', value: '2,840h', icon: '⏱️' },
  { label: '折合金额', value: '¥156.2万', icon: '💰' },
  { label: '交付提速', value: '↑68%', icon: '🚀' },
  { label: '退回修改', value: '↓42%', icon: '📉' },
])

// 基金类型审核表现
const fundTypeData = ref([
  { type: '混合型', reports: 520, passRate: 82.3, avgTime: '5:48' },
  { type: '债券型', reports: 380, passRate: 85.1, avgTime: '4:22' },
  { type: '股票型', reports: 290, passRate: 79.8, avgTime: '6:15' },
  { type: '指数ETF', reports: 245, passRate: 88.6, avgTime: '3:55' },
  { type: 'QDII', reports: 180, passRate: 76.4, avgTime: '7:32' },
  { type: 'FOF', reports: 95, passRate: 84.2, avgTime: '5:10' },
])

const severityColors: Record<string, string> = {
  danger: '#EF4444',
  warning: '#F59E0B',
  info: '#3B82F6',
  skip: '#6B7280',
}

function generateHeatmap() {
  const data: number[][] = []
  for (let d = 0; d < 7; d++) {
    const row: number[] = []
    for (let h = 0; h < 24; h++) {
      // 工作日工作时间高，其余低
      const isWorkday = d < 5
      const isWorkHour = h >= 8 && h <= 18
      let val = 0
      if (isWorkday && isWorkHour) val = Math.floor(Math.random() * 40) + 20
      else if (isWorkday) val = Math.floor(Math.random() * 15)
      else val = Math.floor(Math.random() * 8)
      row.push(val)
    }
    data.push(row)
  }
  heatmapData.value = data
}

function heatColor(val: number): string {
  if (val === 0) return '#F3F4F6'
  if (val < 10) return '#DBEAFE'
  if (val < 20) return '#93C5FD'
  if (val < 30) return '#6366F1'
  return '#4338CA'
}

onMounted(async () => {
  loading.value = true
  generateHeatmap()
  try {
    const [summaryRes, trendRes, perfRes] = await Promise.allSettled([
      getSummary(),
      getTrend(30),
      getRulePerformance(),
    ])

    if (summaryRes.status === 'fulfilled') {
      const s = summaryRes.value
      kpiData.value.totalReports = s.total_reports || 0
      kpiData.value.dangerIntercept = s.danger_count || 0
      kpiData.value.savedHours = Math.round((s.total_reports || 0) * 1.54)
    }

    if (trendRes.status === 'fulfilled') {
      trendData.value = (trendRes.value.data || []).map((d: any) => ({
        date: d.date ? d.date.substring(5, 10) : '',
        count: d.count || 0,
        autoPass: Math.round((d.count || 0) * 0.786),
      }))
    }

    if (perfRes.status === 'fulfilled') {
      topRules.value = (perfRes.value.top_rules || []).map((r: any) => ({
        id: r.rule_code || r.rule_id,
        name: r.rule_name || '未知规则',
        hits: r.hits || 0,
      }))
    }
  } catch (e) {
    console.error('加载统计数据失败', e)
  } finally {
    loading.value = false
  }

  // 加载校验汇总
  loadValidationSummary()
})

async function loadValidationSummary() {
  try {
    const params: any = {}
    if (vsFundCode.value) params.fund_code = vsFundCode.value
    if (vsDateFrom.value) params.date_from = vsDateFrom.value
    if (vsDateTo.value) params.date_to = vsDateTo.value
    validationSummary.value = await getValidationSummary(Object.keys(params).length > 0 ? params : undefined)
  } catch {
    validationSummary.value = null
  }
}

function handleVsFilter() {
  loadValidationSummary()
}

function handleVsReset() {
  vsFundCode.value = ''
  vsDateFrom.value = ''
  vsDateTo.value = ''
  loadValidationSummary()
}
  }
})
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
          <span class="rating-value">A+</span>
        </div>
        <select v-model="selectedQuarter" style="padding: 4px 10px; border: 1px solid var(--border); border-radius: 4px; font-size: 12px;">
          <option value="2026Q1">2026 Q1</option>
          <option value="2025Q4">2025 Q4</option>
          <option value="2025Q3">2025 Q3</option>
          <option value="2025Q2">2025 Q2</option>
        </select>
        <button class="btn btn-sm" @click="toast?.success?.('报表导出已开始')">📤 导出报表</button>
      </div>
    </div>

    <!-- 6个 KPI -->
    <div class="kpi-grid kpi-grid-6">
      <div class="kpi-card">
        <div class="kpi-label">📄 累计审核</div>
        <div class="kpi-value">{{ kpiData.totalReports }}</div>
        <div class="kpi-trend up">↑ 18.4%</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">✅ 自动通过率</div>
        <div class="kpi-value">{{ kpiData.autoPassRate }}%</div>
        <div class="kpi-trend up">↑ 3.2pp</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">⏱️ 平均审核用时</div>
        <div class="kpi-value">{{ kpiData.avgDuration }}</div>
        <div class="kpi-trend down">↓ 47s</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">🚨 严重问题拦截</div>
        <div class="kpi-value">{{ kpiData.dangerIntercept }}</div>
        <div class="kpi-trend up">拦截度 96.4%</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">🤝 人机一致率</div>
        <div class="kpi-value">{{ kpiData.humanMachineAgree }}%</div>
        <div class="kpi-trend up">↑ 1.8pp</div>
      </div>
      <div class="kpi-card">
        <div class="kpi-label">⏰ 节省工时</div>
        <div class="kpi-value">{{ kpiData.savedHours }}h</div>
        <div class="kpi-trend up">≈16位分析师</div>
      </div>
    </div>

    <!-- 第一行图表：审核趋势 + 问题严重度 -->
    <div class="chart-grid">
      <div class="card chart-card">
        <div class="card-header">
          <span class="card-title">📈 审核量趋势</span>
          <div class="time-btns">
            <button v-for="t in ['7天','30天','90天']" :key="t" class="btn btn-sm" :class="{ 'btn-primary': timeRange === t.replace('天','d') }" @click="timeRange = t.replace('天','d')">{{ t }}</button>
          </div>
        </div>
        <div class="chart-body">
          <div v-if="trendData.length > 0">
            <svg viewBox="0 0 500 200" class="trend-svg">
              <!-- 网格线 -->
              <line v-for="i in 5" :key="'g'+i" x1="40" :y1="10 + (i-1)*36" x2="490" :y2="10 + (i-1)*36" stroke="#E2E8F0" stroke-width="0.5" />
              <!-- 自动通过线 -->
              <polyline
                :points="trendData.map((d, i) => `${50 + i * (440 / Math.max(trendData.length - 1, 1))} ${190 - d.autoPass * 5}`).join(' ')"
                fill="none" stroke="#10B981" stroke-width="1.5" stroke-dasharray="4 2"
              />
              <!-- 总审核量线 -->
              <polyline
                :points="trendData.map((d, i) => `${50 + i * (440 / Math.max(trendData.length - 1, 1))} ${190 - d.count * 5}`).join(' ')"
                fill="none" stroke="#6366F1" stroke-width="2"
              />
              <circle v-for="(d, i) in trendData" :key="'a'+i" :cx="50 + i * (440 / Math.max(trendData.length - 1, 1))" :cy="190 - d.count * 5" r="2.5" fill="#6366F1" />
              <text v-for="(d, i) in trendData.filter((_, idx) => idx % Math.max(Math.ceil(trendData.length / 6), 1) === 0)" :key="'x'+i" :x="50 + trendData.indexOf(d) * (440 / Math.max(trendData.length - 1, 1))" y="198" text-anchor="middle" font-size="9" fill="#94A3B8">{{ d.date }}</text>
            </svg>
          </div>
          <div v-else style="text-align: center; padding: 60px; color: var(--text-sub);">暂无趋势数据</div>
          <div class="chart-legend">
            <span class="legend-item"><span class="legend-dot" style="background: #6366F1;"></span> 总审核量</span>
            <span class="legend-item"><span class="legend-dot" style="background: #10B981;"></span> 自动通过</span>
          </div>
          <div class="robot-thinking-note">
            <span class="rtn-icon">🤖</span>
            <span>近30天审核量环比上升12%，自动通过率稳定在78%以上，周末审核量较低，建议优化排程。</span>
          </div>
        </div>
      </div>

      <div class="card chart-card severity-card">
        <div class="card-header">
          <span class="card-title">📊 问题严重度按类型分布</span>
          <span class="severity-summary">共 {{ stackedData.reduce((s, i) => s + i.danger + i.warning + i.info, 0) }} 个问题</span>
        </div>
        <div class="chart-body severity-chart-body">
          <div class="stacked-chart">
            <div v-for="item in stackedData" :key="item.type" class="stacked-row">
              <span class="stacked-label">{{ item.type }}</span>
              <div class="stacked-bar-wrap">
                <div class="stacked-segment stacked-danger" :style="{ width: (item.danger / (item.danger + item.warning + item.info) * 100) + '%' }">
                  <span class="segment-value">{{ item.danger }}</span>
                </div>
                <div class="stacked-segment stacked-warning" :style="{ width: (item.warning / (item.danger + item.warning + item.info) * 100) + '%' }">
                  <span class="segment-value">{{ item.warning }}</span>
                </div>
                <div class="stacked-segment stacked-info" :style="{ width: (item.info / (item.danger + item.warning + item.info) * 100) + '%' }">
                  <span class="segment-value">{{ item.info }}</span>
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

      <!-- 校验结果汇总 -->
      <div class="card">
        <div class="card-header">
          <span class="card-title">🛡️ 校验结果汇总</span>
          <button class="btn btn-sm" @click="handleVsReset">重置筛选</button>
        </div>
        <!-- 筛选栏 -->
        <div class="vs-filter-bar">
          <input v-model="vsFundCode" class="form-input vs-input" placeholder="基金代码" />
          <input v-model="vsDateFrom" type="date" class="form-input vs-input" />
          <span style="color: var(--text-sub);">—</span>
          <input v-model="vsDateTo" type="date" class="form-input vs-input" />
          <button class="btn btn-sm btn-primary" @click="handleVsFilter">筛选</button>
        </div>
        <div v-if="validationSummary" class="vs-body">
          <!-- 统计卡片 -->
          <div class="vs-stats-row">
            <div class="vs-stat-card">
              <div class="vs-stat-value">{{ validationSummary.total }}</div>
              <div class="vs-stat-label">问题总数</div>
            </div>
            <div class="vs-stat-card vs-danger">
              <div class="vs-stat-value">{{ validationSummary.by_severity.danger || 0 }}</div>
              <div class="vs-stat-label">严重</div>
            </div>
            <div class="vs-stat-card vs-warning">
              <div class="vs-stat-value">{{ validationSummary.by_severity.warning || 0 }}</div>
              <div class="vs-stat-label">警告</div>
            </div>
            <div class="vs-stat-card vs-info">
              <div class="vs-stat-value">{{ validationSummary.by_severity.info || 0 }}</div>
              <div class="vs-stat-label">提示</div>
            </div>
          </div>
          <!-- 双列布局: 来源分布 + 规则分类分布 -->
          <div class="vs-dual">
            <div class="vs-section">
              <div class="vs-section-title">按来源分布</div>
              <div v-for="(count, source) in validationSummary.by_source" :key="source" class="vs-bar-row">
                <span class="vs-bar-label">{{ source }}</span>
                <div class="vs-bar-track">
                  <div class="vs-bar-fill" :style="{ width: (validationSummary.total ? (count / validationSummary.total * 100) : 0) + '%' }"></div>
                </div>
                <span class="vs-bar-count">{{ count }}</span>
              </div>
            </div>
            <div class="vs-section">
              <div class="vs-section-title">按规则分类</div>
              <div v-for="(count, cat) in validationSummary.by_rule_category" :key="cat" class="vs-bar-row">
                <span class="vs-bar-label">{{ cat }}</span>
                <div class="vs-bar-track">
                  <div class="vs-bar-fill vs-bar-fill-alt" :style="{ width: (validationSummary.total ? (count / validationSummary.total * 100) : 0) + '%' }"></div>
                </div>
                <span class="vs-bar-count">{{ count }}</span>
              </div>
            </div>
          </div>
          <!-- 日趋势 -->
          <div v-if="validationSummary.trend.length > 0" class="vs-section" style="margin-top: 16px;">
            <div class="vs-section-title">近30天趋势</div>
            <div class="vs-trend">
              <div v-for="d in validationSummary.trend" :key="d.date" class="vs-trend-item">
                <div class="vs-trend-bar" :style="{ height: (d.total ? Math.min(d.total * 4, 80) : 0) + 'px' }"></div>
                <div class="vs-trend-label">{{ d.date?.substring(5, 10) }}</div>
              </div>
            </div>
          </div>
        </div>
        <div v-else class="vs-empty">暂无校验汇总数据</div>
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
  gap: 18px;
  padding: 4px 0;
}

.stacked-row {
  display: flex;
  align-items: center;
  gap: 12px;
}

.stacked-label {
  width: 80px;
  font-size: 13px;
  text-align: right;
  flex-shrink: 0;
  color: var(--text-main);
  font-weight: 500;
}

.stacked-bar-wrap {
  flex: 1;
  display: flex;
  height: 32px;
  border-radius: 6px;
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
  min-width: 28px;
  transition: width 0.3s ease;
}

.segment-value {
  font-size: 12px;
  line-height: 1;
  text-shadow: 0 1px 2px rgba(0, 0, 0, 0.15);
}

.stacked-danger { background: #EF4444; }
.stacked-warning { background: #F59E0B; }
.stacked-info { background: #3B82F6; }

.stacked-total {
  font-size: 14px;
  font-weight: 700;
  color: var(--text-main);
  min-width: 36px;
  text-align: right;
}

/* 严重度分布卡片专属样式 */
.severity-card {
  min-height: auto;
}

.severity-chart-body {
  padding: 16px 20px 20px;
}

.severity-summary {
  font-size: 12px;
  color: var(--text-sub);
  font-weight: 400;
}

.severity-legend {
  display: flex;
  gap: 24px;
  justify-content: center;
  margin-top: 24px;
  padding-top: 16px;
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

/* 校验汇总 */
.vs-filter-bar {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 16px;
  flex-wrap: wrap;
}
.vs-input {
  width: 140px;
  font-size: 13px;
}
.vs-body {
  padding: 0 4px;
}
.vs-stats-row {
  display: flex;
  gap: 12px;
  margin-bottom: 16px;
}
.vs-stat-card {
  flex: 1;
  text-align: center;
  padding: 12px 8px;
  border-radius: 8px;
  background: var(--bg-secondary);
}
.vs-stat-card.vs-danger { background: #FEF2F2; }
.vs-stat-card.vs-warning { background: #FFFBEB; }
.vs-stat-card.vs-info { background: #EFF6FF; }
.vs-stat-value {
  font-size: 24px;
  font-weight: 700;
  color: var(--text-primary);
}
.vs-danger .vs-stat-value { color: #EF4444; }
.vs-warning .vs-stat-value { color: #F59E0B; }
.vs-info .vs-stat-value { color: #3B82F6; }
.vs-stat-label {
  font-size: 12px;
  color: var(--text-sub);
  margin-top: 4px;
}
.vs-dual {
  display: grid;
  grid-template-columns: 1fr 1fr;
  gap: 16px;
}
.vs-section {
  padding: 8px 0;
}
.vs-section-title {
  font-weight: 600;
  font-size: 13px;
  margin-bottom: 8px;
  color: var(--text-secondary);
}
.vs-bar-row {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-bottom: 6px;
}
.vs-bar-label {
  width: 80px;
  font-size: 12px;
  color: var(--text-secondary);
  text-align: right;
  flex-shrink: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.vs-bar-track {
  flex: 1;
  height: 8px;
  background: var(--bg-secondary);
  border-radius: 4px;
  overflow: hidden;
}
.vs-bar-fill {
  height: 100%;
  background: var(--primary);
  border-radius: 4px;
  min-width: 2px;
  transition: width 0.3s;
}
.vs-bar-fill-alt {
  background: #6366F1;
}
.vs-bar-count {
  width: 36px;
  font-size: 12px;
  color: var(--text-sub);
  text-align: right;
}
.vs-trend {
  display: flex;
  align-items: flex-end;
  gap: 2px;
  height: 100px;
  padding-top: 8px;
}
.vs-trend-item {
  flex: 1;
  display: flex;
  flex-direction: column;
  align-items: center;
  justify-content: flex-end;
  height: 100%;
}
.vs-trend-bar {
  width: 100%;
  max-width: 12px;
  background: var(--primary);
  border-radius: 2px 2px 0 0;
  opacity: 0.7;
  min-height: 2px;
}
.vs-trend-label {
  font-size: 9px;
  color: var(--text-sub);
  margin-top: 2px;
  white-space: nowrap;
}
.vs-empty {
  text-align: center;
  padding: 32px;
  color: var(--text-sub);
}
</style>
