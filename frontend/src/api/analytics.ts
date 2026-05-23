/**
 * 统计分析接口
 */
import client from './client'

export async function getDashboard() {
  const res = await client.get('/analytics/dashboard')
  return res.data
}

export async function getSummary() {
  const res = await client.get('/analytics/summary')
  return res.data
}

export async function getTrend(days: number = 30) {
  const res = await client.get('/analytics/trend', { params: { days } })
  return res.data
}

export async function getIssueDistribution() {
  const res = await client.get('/analytics/issue-distribution')
  return res.data
}

export async function getRulePerformance() {
  const res = await client.get('/analytics/rule-performance')
  return res.data
}

export interface ValidationSummaryParams {
  fund_code?: string
  date_from?: string
  date_to?: string
}

export interface ValidationSummary {
  total: number
  by_severity: Record<string, number>
  by_source: Record<string, number>
  by_rule_category: Record<string, number>
  by_status: Record<string, number>
  trend: Array<{ date: string; total: number; danger: number }>
}

export async function getValidationSummary(params?: ValidationSummaryParams): Promise<ValidationSummary> {
  const res = await client.get('/analytics/validation-summary', { params })
  return res.data
}
