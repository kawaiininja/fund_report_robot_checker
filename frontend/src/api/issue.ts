/**
 * 问题相关接口
 */
import client from './client'
import { type Issue } from './report'

export interface IssueListResult {
  total: number
  page: number
  pageSize: number
  items: Issue[]
}

function mapIssue(data: any): Issue {
  return {
    id: data.id,
    reportId: data.report_id,
    severity: data.severity,
    section: data.section,
    sectionTitle: data.section_title || data.section,
    title: data.title,
    description: data.description,
    ruleId: data.rule_id,
    highlightPos: data.highlight_pos,
    status: data.status,
    handler: data.handler,
    handledAt: data.handled_at,
    createdAt: data.created_at,
    diffValue: data.diff_value,
    aiSuggestion: data.ai_suggestion,
    fundType: data.fund_type ?? null,
    issueSource: data.issue_source ?? null,
    elementType: data.element_type ?? null,
  }
}

export async function listIssues(params?: {
  reportId?: string
  severity?: string
  status?: string
  page?: number
  pageSize?: number
}): Promise<IssueListResult> {
  const queryParams: any = {}
  if (params?.reportId) queryParams.report_id = params.reportId
  if (params?.severity) queryParams.severity = params.severity
  if (params?.status) queryParams.status = params.status
  if (params?.page) queryParams.page = params.page
  if (params?.pageSize) queryParams.page_size = params.pageSize

  const res = await client.get('/issues', { params: queryParams })
  return {
    total: res.data.total,
    page: res.data.page,
    pageSize: res.data.page_size,
    items: (res.data.items || []).map(mapIssue),
  }
}

export async function getIssue(issueId: string): Promise<Issue> {
  const res = await client.get(`/issues/${issueId}`)
  return mapIssue(res.data)
}

export async function updateIssueStatus(issueId: string, status: string) {
  const res = await client.patch(`/issues/${issueId}/status`, { status })
  return res.data
}

/** 导出问题列表为 CSV */
export function getIssuesExportUrl(params?: {
  reportId?: string
  severity?: string
  status?: string
}): string {
  const base = '/api/issues/export'
  const queryParts: string[] = []
  if (params?.reportId) queryParts.push(`report_id=${params.reportId}`)
  if (params?.severity) queryParts.push(`severity=${params.severity}`)
  if (params?.status) queryParts.push(`status=${params.status}`)
  return queryParts.length ? `${base}?${queryParts.join('&')}` : base
}
