/**
 * 统计报表接口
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
