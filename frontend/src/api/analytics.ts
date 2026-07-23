/**
 * 统计分析接口
 */
import client from './client'

export interface AnalyticsDeltas {
  reportsDeltaPct: number
  autoPassDeltaPp: number
  durationDeltaSec: number
  agreeDeltaPp: number
}

export interface AnalyticsSummary {
  totalReports: number
  totalIssues: number
  totalRules: number
  periodReports: number
  periodIssues: number
  periodDangerCount: number
  periodDangerHandled: number
  autoPassRate: number
  avgDuration: string
  humanMachineConfirmRate: number
  savedHours: number
  interceptRate: number
  perfRating: string
  analystEquiv: number
  dangerRate: number
  dangerCount: number
  deltas: AnalyticsDeltas
}

export interface TrendPoint {
  date: string
  count: number
  autoPass: number
}

export interface TrendResponse {
  days: number | null
  period: 'days' | 'quarter'
  data: TrendPoint[]
}

export interface CostSavings {
  savedHours: number
  savedAmountWan: number
  speedupPct: number
  nonDangerRatioPct: number
  hourlyRate: number
  manualHoursPerReport: number
}

export interface IssueSeverityStack {
  type: string
  danger: number
  warning: number
  info: number
}

export interface IssueDistribution {
  distribution: Record<string, number>
  stackedBySource: IssueSeverityStack[]
}

export interface RulePerformanceItem {
  ruleId: string
  ruleCode: string
  ruleName: string
  hits: number
}

export interface RulePerformance {
  topRules: RulePerformanceItem[]
}

export interface RobotDimension {
  label: string
  value: number
}

export interface RobotPerformance {
  dimensions: RobotDimension[]
}

export interface GrowthTimelineEvent {
  date: string
  event: string
  type: string
}

export interface GrowthTimeline {
  events: GrowthTimelineEvent[]
}

export interface ValidationSummary {
  total: number
  bySeverity: Record<string, number>
  bySource: Record<string, number>
  byRuleCategory: Record<string, number>
  byStatus: Record<string, number>
  trend: Array<{ date: string; total: number; danger: number }>
}

function mapAnalyticsDeltas(raw: Record<string, unknown>): AnalyticsDeltas {
  return {
    reportsDeltaPct: Number(raw.reports_delta_pct ?? 0),
    autoPassDeltaPp: Number(raw.auto_pass_delta_pp ?? 0),
    durationDeltaSec: Number(raw.duration_delta_sec ?? 0),
    agreeDeltaPp: Number(raw.agree_delta_pp ?? 0),
  }
}

export function mapAnalyticsSummary(raw: Record<string, unknown>): AnalyticsSummary {
  const confirmRate = Number(
    raw.human_machine_confirm_rate ?? raw.human_machine_agree ?? 0,
  )
  return {
    totalReports: Number(raw.total_reports ?? 0),
    totalIssues: Number(raw.total_issues ?? 0),
    totalRules: Number(raw.total_rules ?? 0),
    periodReports: Number(raw.period_reports ?? 0),
    periodIssues: Number(raw.period_issues ?? 0),
    periodDangerCount: Number(raw.period_danger_count ?? 0),
    periodDangerHandled: Number(raw.period_danger_handled ?? 0),
    autoPassRate: Number(raw.auto_pass_rate ?? 0),
    avgDuration: String(raw.avg_duration ?? '0:00'),
    humanMachineConfirmRate: confirmRate,
    savedHours: Number(raw.saved_hours ?? 0),
    interceptRate: Number(raw.intercept_rate ?? 0),
    perfRating: String(raw.perf_rating ?? '-'),
    analystEquiv: Number(raw.analyst_equiv ?? 0),
    dangerRate: Number(raw.danger_rate ?? 0),
    dangerCount: Number(raw.danger_count ?? 0),
    deltas: mapAnalyticsDeltas((raw.deltas as Record<string, unknown>) ?? {}),
  }
}

export function mapTrendResponse(raw: Record<string, unknown>): TrendResponse {
  const data = (raw.data as Record<string, unknown>[] | undefined) ?? []
  return {
    days: raw.days == null ? null : Number(raw.days),
    period: (raw.period as TrendResponse['period']) ?? 'days',
    data: data.map((d) => ({
      date: d.date ? String(d.date).substring(5, 10) : '',
      count: Number(d.count ?? 0),
      autoPass: Number(d.auto_pass ?? 0),
    })),
  }
}

export function mapCostSavings(raw: Record<string, unknown>): CostSavings {
  const nonDangerRatio = Number(
    raw.non_danger_ratio_pct ?? raw.return_reduction_pct ?? 0,
  )
  return {
    savedHours: Number(raw.saved_hours ?? 0),
    savedAmountWan: Number(raw.saved_amount_wan ?? 0),
    speedupPct: Number(raw.speedup_pct ?? 0),
    nonDangerRatioPct: nonDangerRatio,
    hourlyRate: Number(raw.hourly_rate ?? 0),
    manualHoursPerReport: Number(raw.manual_hours_per_report ?? 0),
  }
}

export function mapIssueDistribution(raw: Record<string, unknown>): IssueDistribution {
  const stacked = (raw.stacked_by_source as Record<string, unknown>[] | undefined) ?? []
  return {
    distribution: (raw.distribution as Record<string, number>) ?? {},
    stackedBySource: stacked.map((item) => ({
      type: String(item.type ?? ''),
      danger: Number(item.danger ?? 0),
      warning: Number(item.warning ?? 0),
      info: Number(item.info ?? 0),
    })),
  }
}

export function mapRulePerformance(raw: Record<string, unknown>): RulePerformance {
  const topRules = (raw.top_rules as Record<string, unknown>[] | undefined) ?? []
  return {
    topRules: topRules.map((r) => ({
      ruleId: String(r.rule_id ?? ''),
      ruleCode: String(r.rule_code ?? ''),
      ruleName: String(r.rule_name ?? ''),
      hits: Number(r.hits ?? 0),
    })),
  }
}

export function mapRobotPerformance(raw: Record<string, unknown>): RobotPerformance {
  const dimensions = (raw.dimensions as Record<string, unknown>[] | undefined) ?? []
  return {
    dimensions: dimensions.map((d) => ({
      label: String(d.label ?? ''),
      value: Number(d.value ?? 0),
    })),
  }
}

export function mapGrowthTimeline(raw: Record<string, unknown>): GrowthTimeline {
  const events = (raw.events as Record<string, unknown>[] | undefined) ?? []
  return {
    events: events.map((e) => ({
      date: String(e.date ?? ''),
      event: String(e.event ?? ''),
      type: String(e.type ?? ''),
    })),
  }
}

export function mapValidationSummary(raw: Record<string, unknown>): ValidationSummary {
  const trend = (raw.trend as Record<string, unknown>[] | undefined) ?? []
  return {
    total: Number(raw.total ?? 0),
    bySeverity: (raw.by_severity as Record<string, number>) ?? {},
    bySource: (raw.by_source as Record<string, number>) ?? {},
    byRuleCategory: (raw.by_rule_category as Record<string, number>) ?? {},
    byStatus: (raw.by_status as Record<string, number>) ?? {},
    trend: trend.map((t) => ({
      date: String(t.date ?? ''),
      total: Number(t.total ?? 0),
      danger: Number(t.danger ?? 0),
    })),
  }
}

export async function getDashboard() {
  const res = await client.get('/analytics/dashboard')
  return res.data
}

export async function getSummary(options?: {
  quarter?: string
  period?: 'today'
}): Promise<AnalyticsSummary> {
  const params: Record<string, string> = {}
  if (options?.quarter) params.quarter = options.quarter
  if (options?.period) params.period = options.period
  const res = await client.get('/analytics/summary', { params })
  return mapAnalyticsSummary(res.data)
}

export async function getTrend(days: number = 30, quarter?: string): Promise<TrendResponse> {
  const params: Record<string, unknown> = { days }
  if (quarter) params.quarter = quarter
  const res = await client.get('/analytics/trend', { params })
  return mapTrendResponse(res.data)
}

export async function getIssueDistribution(excludeClosed: boolean = true): Promise<IssueDistribution> {
  const res = await client.get('/analytics/issue-distribution', {
    params: { exclude_closed: excludeClosed },
  })
  return mapIssueDistribution(res.data)
}

export async function getRulePerformance(): Promise<RulePerformance> {
  const res = await client.get('/analytics/rule-performance')
  return mapRulePerformance(res.data)
}

export async function getHeatmap(): Promise<number[][]> {
  const res = await client.get('/analytics/heatmap')
  return (res.data.matrix as number[][]) ?? []
}

export async function getRobotPerformance(): Promise<RobotPerformance> {
  const res = await client.get('/analytics/robot-performance')
  return mapRobotPerformance(res.data)
}

export async function getCostSavings(): Promise<CostSavings> {
  const res = await client.get('/analytics/cost-savings')
  return mapCostSavings(res.data)
}

export async function getGrowthTimeline(): Promise<GrowthTimeline> {
  const res = await client.get('/analytics/growth-timeline')
  return mapGrowthTimeline(res.data)
}

export async function getValidationSummary(params?: {
  fundCode?: string
  dateFrom?: string
  dateTo?: string
}): Promise<ValidationSummary> {
  const res = await client.get('/analytics/validation-summary', {
    params: {
      fund_code: params?.fundCode,
      date_from: params?.dateFrom,
      date_to: params?.dateTo,
    },
  })
  return mapValidationSummary(res.data)
}
