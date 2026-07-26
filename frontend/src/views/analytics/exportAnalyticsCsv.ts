import type {
  AnalyticsDeltas,
  GrowthTimelineEvent,
  IssueSeverityStack,
  RobotDimension,
  TrendPoint,
} from '@/api/analytics'
import type { AnalyticsCostCard, AnalyticsKpiData, AnalyticsTopRule } from './useAnalyticsData'

/** 将当前统计分析数据导出为 CSV（UTF-8 BOM） */
export function buildAnalyticsCsv(payload: {
  quarterLabel: string
  kpi: AnalyticsKpiData
  deltas: AnalyticsDeltas
  perfRating: string
  interceptRate: number
  analystEquiv: number
  insight: string
  trend: TrendPoint[]
  severity: IssueSeverityStack[]
  radar: RobotDimension[]
  topRules: AnalyticsTopRule[]
  timeline: GrowthTimelineEvent[]
  cost: AnalyticsCostCard[]
}): string {
  const lines: string[] = []
  const esc = (v: unknown) => {
    const s = String(v ?? '')
    return /[",\n]/.test(s) ? `"${s.replace(/"/g, '""')}"` : s
  }
  const row = (...cells: unknown[]) => cells.map(esc).join(',')

  lines.push(row('模块', '指标', '值', '备注'))
  lines.push(row('筛选', '时间范围', payload.quarterLabel, ''))
  lines.push(row('KPI', '累计审核', payload.kpi.totalReports, ''))
  lines.push(row('KPI', '本周期审核', payload.kpi.periodReports, `环比 ${payload.deltas.reportsDeltaPct}%`))
  lines.push(row('KPI', '自动通过率%', payload.kpi.autoPassRate, `环比 ${payload.deltas.autoPassDeltaPp}pp`))
  lines.push(row('KPI', '平均审核用时', payload.kpi.avgDuration, `delta ${payload.deltas.durationDeltaSec}s`))
  lines.push(row('KPI', '严重问题拦截', payload.kpi.dangerIntercept, `拦截度 ${payload.interceptRate}%`))
  lines.push(row('KPI', '人工确认率%', payload.kpi.humanMachineConfirmRate, `环比 ${payload.deltas.agreeDeltaPp}pp`))
  lines.push(row('KPI', '节省工时', payload.kpi.savedHours, `≈${payload.analystEquiv}位分析师`))
  lines.push(row('KPI', '绩效评级', payload.perfRating, ''))
  lines.push(row('洞察', '摘要', payload.insight, ''))

  for (const c of payload.cost) {
    lines.push(row('成本', c.label, c.value, ''))
  }

  lines.push('')
  lines.push(row('趋势日期', '总审核量', '自动通过'))
  for (const t of payload.trend) {
    lines.push(row(t.date, t.count, t.autoPass))
  }

  lines.push('')
  lines.push(row('问题类型', '严重', '警告', '提示'))
  for (const s of payload.severity) {
    lines.push(row(s.type, s.danger, s.warning, s.info))
  }

  lines.push('')
  lines.push(row('雷达维度', '得分'))
  for (const r of payload.radar) {
    lines.push(row(r.label, r.value))
  }

  lines.push('')
  lines.push(row('规则编号', '规则名称', '命中次数'))
  for (const r of payload.topRules) {
    lines.push(row(r.id, r.name, r.hits))
  }

  lines.push('')
  lines.push(row('时间线日期', '类型', '事件'))
  for (const e of payload.timeline) {
    lines.push(row(e.date, e.type, e.event))
  }

  return lines.join('\n')
}

export function downloadAnalyticsCsv(csv: string, filename?: string): void {
  const name = filename || `统计分析_${new Date().toISOString().slice(0, 10)}.csv`
  const blob = new Blob(['\uFEFF' + csv], { type: 'text/csv;charset=utf-8;' })
  const url = URL.createObjectURL(blob)
  const a = document.createElement('a')
  a.href = url
  a.download = name
  a.click()
  URL.revokeObjectURL(url)
}
