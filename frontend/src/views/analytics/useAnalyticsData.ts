import type {
  AnalyticsDeltas,
  CostSavings,
  GrowthTimelineEvent,
  IssueSeverityStack,
  RobotDimension,
  RulePerformanceItem,
  TrendPoint,
} from '@/api/analytics'
import {
  getCostSavings,
  getGrowthTimeline,
  getHeatmap,
  getIssueDistribution,
  getRobotPerformance,
  getRulePerformance,
  getSummary,
  getTrend,
} from '@/api/analytics'
import { computed, ref, watch, type Ref } from 'vue'

const TREND_DAYS_MAP: Record<string, number> = { '7d': 7, '30d': 30, '90d': 90 }

const DEFAULT_RADAR: RobotDimension[] = [
  { label: '数值勾稽', value: 0 },
  { label: '文字审核', value: 0 },
  { label: '规则引擎', value: 0 },
  { label: '人工标注', value: 0 },
]

export interface AnalyticsKpiData {
  totalReports: number
  periodReports: number
  autoPassRate: number
  avgDuration: string
  dangerIntercept: number
  humanMachineConfirmRate: number
  savedHours: number
}

export interface AnalyticsTopRule {
  id: string
  name: string
  hits: number
}

export interface AnalyticsCostCard {
  label: string
  value: string
  icon: string
}

export function generateInsight(trendData: TrendPoint[], heatmapData: number[][]): string {
  if (trendData.length < 2) {
    return '数据积累中，暂无足够趋势信息。'
  }
  const recent = trendData.slice(-7)
  const totalRecent = recent.reduce((s, d) => s + d.count, 0)
  const autoPassRecent = recent.reduce((s, d) => s + d.autoPass, 0)
  const avgRate = totalRecent > 0 ? Math.round((autoPassRecent / totalRecent) * 100) : 0

  const prev = trendData.slice(-14, -7)
  const totalPrev = prev.reduce((s, d) => s + d.count, 0)
  const changePct = totalPrev > 0 ? Math.round(((totalRecent - totalPrev) / totalPrev) * 100) : 0

  const parts: string[] = []
  if (changePct !== 0) {
    parts.push(`近7天审核量环比${changePct > 0 ? '上升' : '下降'}${Math.abs(changePct)}%`)
  }
  parts.push(`自动通过率${avgRate}%`)
  if (avgRate >= 75) {
    parts.push('表现稳定')
  }
  if (heatmapData.length > 0) {
    const weekendTotal = heatmapData.slice(5).flat().reduce((s, v) => s + v, 0)
    if (weekendTotal === 0) {
      parts.push('周末无审核活动，建议优化排程')
    }
  }
  return parts.join('，') + '。'
}

export function useAnalyticsData(options?: {
  timeRange?: Ref<string>
  selectedQuarter?: Ref<string>
}) {
  const timeRange = options?.timeRange ?? ref('30d')
  const selectedQuarter = options?.selectedQuarter ?? ref('')
  const loading = ref(false)

  const kpiData = ref<AnalyticsKpiData>({
    totalReports: 0,
    periodReports: 0,
    autoPassRate: 0,
    avgDuration: '0:00',
    dangerIntercept: 0,
    humanMachineConfirmRate: 0,
    savedHours: 0,
  })
  const kpiDeltas = ref<AnalyticsDeltas>({
    reportsDeltaPct: 0,
    autoPassDeltaPp: 0,
    durationDeltaSec: 0,
    agreeDeltaPp: 0,
  })
  const perfRating = ref('-')
  const interceptRate = ref(0)
  const analystEquiv = ref(0)

  const trendData = ref<TrendPoint[]>([])
  const stackedData = ref<IssueSeverityStack[]>([])
  const topRules = ref<AnalyticsTopRule[]>([])
  const radarData = ref<RobotDimension[]>([...DEFAULT_RADAR])
  const heatmapData = ref<number[][]>([])
  const timeline = ref<GrowthTimelineEvent[]>([])
  const costData = ref<AnalyticsCostCard[]>([
    { label: '累计节省', value: '0h', icon: '⏱️' },
    { label: '折合金额', value: '¥0万', icon: '💰' },
    { label: '交付提速', value: '↑0%', icon: '🚀' },
    { label: '非严重问题占比', value: '↓0%', icon: '📉' },
  ])
  const rawCost = ref<CostSavings | null>(null)
  const aiInsight = ref('数据加载中…')

  const quarterOptions = computed(() => {
    const now = new Date()
    const opts: string[] = []
    for (let i = 0; i < 8; i++) {
      const d = new Date(now.getFullYear(), now.getMonth() - i * 3, 1)
      const y = d.getFullYear()
      const q = Math.floor(d.getMonth() / 3) + 1
      opts.push(`${y}Q${q}`)
    }
    return [...new Set(opts)]
  })

  function formatQuarter(q: string): string {
    if (!q) return '近30天'
    const match = q.match(/^(\d{4})Q([1-4])$/)
    if (!match) return q
    return `${match[1]} Q${match[2]}`
  }

  async function loadTrend() {
    const quarterParam = selectedQuarter.value || undefined
    const days = TREND_DAYS_MAP[timeRange.value] ?? 30
    try {
      const res = await getTrend(days, quarterParam)
      trendData.value = res.data
      aiInsight.value = generateInsight(trendData.value, heatmapData.value)
    } catch (e) {
      console.error('加载趋势数据失败', e)
    }
  }

  async function loadData() {
    loading.value = true
    try {
      const quarterParam = selectedQuarter.value || undefined
      const [
        summaryRes,
        trendRes,
        perfRes,
        distRes,
        radarRes,
        heatmapRes,
        costRes,
        timelineRes,
      ] = await Promise.allSettled([
        getSummary(quarterParam ? { quarter: quarterParam } : undefined),
        getTrend(TREND_DAYS_MAP[timeRange.value] ?? 30, quarterParam),
        getRulePerformance(),
        getIssueDistribution(),
        getRobotPerformance(),
        getHeatmap(),
        getCostSavings(),
        getGrowthTimeline(),
      ])

      if (summaryRes.status === 'fulfilled') {
        const s = summaryRes.value
        kpiData.value = {
          totalReports: s.totalReports,
          periodReports: s.periodReports,
          autoPassRate: s.autoPassRate,
          avgDuration: s.avgDuration,
          dangerIntercept: s.periodDangerHandled,
          humanMachineConfirmRate: s.humanMachineConfirmRate,
          savedHours: s.savedHours,
        }
        perfRating.value = s.perfRating
        interceptRate.value = s.interceptRate
        analystEquiv.value = s.analystEquiv
        kpiDeltas.value = { ...s.deltas }
      }

      if (trendRes.status === 'fulfilled') {
        trendData.value = trendRes.value.data
      }

      if (distRes.status === 'fulfilled' && distRes.value.stackedBySource.length > 0) {
        stackedData.value = distRes.value.stackedBySource
      }

      if (perfRes.status === 'fulfilled') {
        topRules.value = perfRes.value.topRules.map((r: RulePerformanceItem) => ({
          id: r.ruleCode || r.ruleId,
          name: r.ruleName || '未知规则',
          hits: r.hits,
        }))
      }

      if (radarRes.status === 'fulfilled') {
        radarData.value = radarRes.value.dimensions
      }

      if (heatmapRes.status === 'fulfilled') {
        heatmapData.value = heatmapRes.value
      }

      if (costRes.status === 'fulfilled') {
        const c = costRes.value
        rawCost.value = c
        costData.value = [
          { label: '累计节省', value: `${c.savedHours.toLocaleString()}h`, icon: '⏱️' },
          { label: '折合金额', value: `¥${c.savedAmountWan}万`, icon: '💰' },
          { label: '交付提速', value: `↑${c.speedupPct}%`, icon: '🚀' },
          { label: '非严重问题占比', value: `${c.nonDangerRatioPct}%`, icon: '📉' },
        ]
      }

      if (timelineRes.status === 'fulfilled') {
        timeline.value = timelineRes.value.events
      }

      aiInsight.value = generateInsight(trendData.value, heatmapData.value)
    } catch (e) {
      console.error('加载统计数据失败', e)
    } finally {
      loading.value = false
    }
  }

  watch(selectedQuarter, () => {
    loadData()
  })

  watch(timeRange, () => {
    if (!selectedQuarter.value) {
      loadTrend()
    }
  })

  return {
    timeRange,
    selectedQuarter,
    loading,
    kpiData,
    kpiDeltas,
    perfRating,
    interceptRate,
    analystEquiv,
    trendData,
    stackedData,
    topRules,
    radarData,
    heatmapData,
    timeline,
    costData,
    rawCost,
    aiInsight,
    quarterOptions,
    formatQuarter,
    loadData,
    loadTrend,
  }
}
