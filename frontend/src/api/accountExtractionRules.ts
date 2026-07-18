/**
 * 账务数据提取规则表接口
 * 对接后端 /api/account-extraction-rules（DB 表 ext_account_rule）
 */
import client from './client'

export interface AccountRuleSheet {
  name: string
  rows: number
}

export interface AccountRuleListResult {
  sheet: string
  headers: string[]
  items: Record<string, string>[]
  total: number
  page: number
  page_size: number
  total_pages: number
}

export async function listAccountRuleSheets(): Promise<{ sheets: AccountRuleSheet[]; filename: string }> {
  const res = await client.get('/account-extraction-rules/sheets')
  return res.data
}

export async function listAccountRules(params: {
  sheet?: string
  page?: number
  pageSize?: number
  search?: string
}): Promise<AccountRuleListResult> {
  const queryParams: any = {}
  if (params.sheet) queryParams.sheet = params.sheet
  if (params.page) queryParams.page = params.page
  if (params.pageSize) queryParams.page_size = params.pageSize
  if (params.search) queryParams.search = params.search
  const res = await client.get('/account-extraction-rules', { params: queryParams })
  return res.data
}

export async function addAccountRuleRow(sheet: string, data: Record<string, string>) {
  const res = await client.post('/account-extraction-rules/rows', { data }, { params: { sheet } })
  return res.data
}

export async function updateAccountRuleRow(sheet: string, recordId: string, data: Record<string, string>) {
  const res = await client.put(`/account-extraction-rules/rows/${recordId}`, { data }, { params: { sheet } })
  return res.data
}

export async function deleteAccountRuleRow(sheet: string, recordId: string) {
  const res = await client.delete(`/account-extraction-rules/rows/${recordId}`, { params: { sheet } })
  return res.data
}

export async function exportAccountRuleSheet(sheet: string): Promise<void> {
  const url = `/api/account-extraction-rules/export?sheet=${encodeURIComponent(sheet)}`
  const token = localStorage.getItem('access_token') || ''
  const res = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
  if (!res.ok) throw new Error('导出失败')
  const blob = await res.blob()
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = `账务数据提取规则表_${sheet}.xlsx`
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(link.href)
}

export async function importAccountRuleRows(sheet: string, file: File) {
  const formData = new FormData()
  formData.append('file', file)
  const res = await client.post('/account-extraction-rules/import', formData, {
    params: { sheet },
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 120000,
  })
  return res.data
}
