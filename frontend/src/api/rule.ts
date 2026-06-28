/**
 * 规则相关接口
 */
import client from './client'

export interface Rule {
  id: string
  parentId: string | null
  category: string
  code: string
  name: string
  description: string | null
  expression: string | null
  severity: string
  enabled: boolean
  createdAt: string | null
  scope?: string
  hits?: number
  version?: string
  hitRate?: string
  status?: string
}

export interface RuleListResponse {
  total: number
  page: number
  pageSize: number
  items: Rule[]
}

function mapRule(data: any): Rule {
  return {
    id: data.id,
    parentId: data.parent_id,
    category: data.category,
    code: data.code,
    name: data.name,
    description: data.description,
    expression: data.expression,
    severity: data.severity,
    enabled: data.enabled,
    createdAt: data.created_at,
    scope: data.scope,
    hits: data.hits,
    version: data.version,
    hitRate: data.hit_rate,
    status: data.status,
  }
}

export async function listRules(params?: {
  category?: string
  enabled?: boolean
  page?: number
  pageSize?: number
}): Promise<RuleListResponse> {
  const queryParams: any = {}
  if (params?.category) queryParams.category = params.category
  if (params?.enabled !== undefined) queryParams.enabled = params.enabled
  if (params?.page) queryParams.page = params.page
  if (params?.pageSize) queryParams.page_size = params.pageSize

  const res = await client.get('/rules', { params: queryParams })
  return {
    total: res.data.total,
    page: res.data.page,
    pageSize: res.data.page_size,
    items: (res.data.items || []).map(mapRule),
  }
}

export async function getRule(ruleId: string): Promise<Rule> {
  const res = await client.get(`/rules/${ruleId}`)
  return mapRule(res.data)
}

export async function createRule(data: {
  category: string
  code: string
  name: string
  description?: string
  expression?: string
  severity?: string
  parentId?: string
}): Promise<Rule> {
  const body: any = {
    category: data.category,
    code: data.code,
    name: data.name,
  }
  if (data.description) body.description = data.description
  if (data.expression) body.expression = data.expression
  if (data.severity) body.severity = data.severity
  if (data.parentId) body.parent_id = data.parentId

  const res = await client.post('/rules', body)
  return mapRule(res.data)
}

export async function toggleRule(ruleId: string): Promise<{ id: string; enabled: boolean }> {
  const res = await client.patch(`/rules/${ruleId}/toggle`)
  return res.data
}

// ---- 导出规则 ----
export async function exportRules(params?: { category?: string; enabled?: boolean }): Promise<Blob> {
  const res = await client.get('/rules/export', {
    params: { category: params?.category, enabled: params?.enabled },
    responseType: 'blob',
  })
  return res.data
}

// ---- 导入规则 ----
export async function importRules(file: File): Promise<{ imported: number; skipped: number }> {
  const formData = new FormData()
  formData.append('file', file)
  const res = await client.post('/rules/import', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return res.data
}
