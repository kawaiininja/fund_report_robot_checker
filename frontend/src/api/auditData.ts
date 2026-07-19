/**
 * 审计报告上传/查询/清空/导出接口
 * 对接后端 /api/reports/{id}/audit-files|audit-fields|audit-fields/export|audit-extract/export
 */
import client from './client'

export interface AuditReconSummary {
  recon_run_id: string
  rules_total: number
  rules_passed: number
  rules_failed: number
  rules_skipped: number
}

export interface AuditFileResult {
  filename: string
  fund_full_name: string
  fund_code: string
  fund_matched: boolean | null
  cells: number
  ambiguous_alerts: string[]
  unmatched_sheets: string[]
}

export interface AuditUploadResult {
  success: boolean
  stored_files: number
  files: AuditFileResult[]
  fields_persisted: number
  audit_recon: AuditReconSummary | null
  audit_recon_error: string | null
}

export interface AuditField {
  key: string
  raw_value: string
  numeric_value: number | null
}

export async function uploadAuditFiles(reportId: string, files: File[]): Promise<AuditUploadResult> {
  const formData = new FormData()
  for (const f of files) formData.append('files', f)
  const res = await client.post(`/reports/${reportId}/audit-files`, formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 300000,
  })
  return res.data
}

export async function listAuditFields(reportId: string): Promise<{ fields: AuditField[]; count: number }> {
  const res = await client.get(`/reports/${reportId}/audit-fields`)
  return res.data
}

export async function clearAuditFields(reportId: string): Promise<{ success: boolean; deleted: number }> {
  const res = await client.delete(`/reports/${reportId}/audit-fields`)
  return res.data
}

async function downloadBlob(url: string, fallbackName: string): Promise<void> {
  const res = await client.get(url, { responseType: 'blob' })
  const disposition: string = res.headers['content-disposition'] || ''
  const match = disposition.match(/filename\*=UTF-8''([^;]+)/) || disposition.match(/filename="?([^";]+)"?/)
  const name = match ? decodeURIComponent(match[1]) : fallbackName
  const blobUrl = URL.createObjectURL(res.data)
  const a = document.createElement('a')
  a.href = blobUrl
  a.download = name
  a.click()
  URL.revokeObjectURL(blobUrl)
}

export type AuditExportKind = 'fields' | 'raw' | 'selective' | 'compress'

export async function downloadAuditExport(reportId: string, kind: AuditExportKind): Promise<void> {
  if (kind === 'fields') {
    await downloadBlob(`/reports/${reportId}/audit-fields/export?format=xlsx`, '审计数据.xlsx')
  } else {
    await downloadBlob(`/reports/${reportId}/audit-extract/export?stage=${kind}`, `审计报告_${kind}.xlsx`)
  }
}
