/**
 * 表格提取规则表接口
 * 对接后端 /api/extraction-rules，读取 docs/rule_engine/表格提取规则表.xlsx
 * 支持行级 CRUD + 导入导出
 */
import client from './client'

export interface ExtractionRuleSheet {
  name: string
  rows: number
}

export interface ExtractionRuleListResult {
  sheet: string
  headers: string[]
  items: Record<string, string>[]
  total: number
  page: number
  page_size: number
  total_pages: number
}

/** 列出所有 sheet */
export async function listExtractionRuleSheets(): Promise<{ sheets: ExtractionRuleSheet[]; filename: string }> {
  const res = await client.get('/extraction-rules/sheets')
  return res.data
}

/** 读取指定 sheet 数据（分页 + 搜索 + 报告类型筛选） */
export async function listExtractionRules(params: {
  sheet?: string
  page?: number
  pageSize?: number
  search?: string
  reportType?: string
}): Promise<ExtractionRuleListResult> {
  const queryParams: any = {}
  if (params.sheet) queryParams.sheet = params.sheet
  if (params.page) queryParams.page = params.page
  if (params.pageSize) queryParams.page_size = params.pageSize
  if (params.search) queryParams.search = params.search
  if (params.reportType) queryParams.report_type = params.reportType
  const res = await client.get('/extraction-rules', { params: queryParams })
  return res.data
}

/** 新增行 */
export async function addExtractionRuleRow(sheet: string, data: Record<string, string>): Promise<{ message: string; row: Record<string, string> }> {
  const res = await client.post('/extraction-rules/rows', { data }, { params: { sheet } })
  return res.data
}

/** 更新行 */
export async function updateExtractionRuleRow(sheet: string, rowIndex: number, data: Record<string, string>): Promise<{ message: string; row: Record<string, string> }> {
  const res = await client.put(`/extraction-rules/rows/${rowIndex}`, { data }, { params: { sheet } })
  return res.data
}

/** 删除行 */
export async function deleteExtractionRuleRow(sheet: string, rowIndex: number): Promise<{ message: string; row_index: number }> {
  const res = await client.delete(`/extraction-rules/rows/${rowIndex}`, { params: { sheet } })
  return res.data
}

/** 导出 sheet 为 Excel */
export async function exportExtractionRuleSheet(sheet: string): Promise<void> {
  const url = `/api/extraction-rules/export?sheet=${encodeURIComponent(sheet)}`
  const token = localStorage.getItem('access_token') || ''
  const res = await fetch(url, { headers: { Authorization: `Bearer ${token}` } })
  if (!res.ok) throw new Error('导出失败')
  const blob = await res.blob()
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = `表格提取规则表_${sheet}.xlsx`
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(link.href)
}

/** 从 Excel 导入数据到指定 sheet（追加） */
export async function importExtractionRuleRows(sheet: string, file: File): Promise<{ message: string; imported: number }> {
  const formData = new FormData()
  formData.append('file', file)
  const res = await client.post('/extraction-rules/import', formData, {
    params: { sheet },
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 120000,
  })
  return res.data
}
