/**
 * 账务数据上传/查询/清空接口
 * 对接后端 /api/reports/{id}/account-files|account-fields
 */
import client from './client'

export interface AccountUploadResult {
  success: boolean
  stored_files: number
  funds_matched: string[]
  fields_persisted: number
  imported_tables: string[]
  skipped_fund_codes: string[]
  errors: string[]
  accounting_recon: {
    recon_run_id: string
    rules_total: number
    rules_passed: number
    rules_failed: number
    rules_skipped: number
  } | null
  accounting_recon_error: string | null
}

export interface AccountField {
  key: string
  raw_value: string
  numeric_value: number | null
}

export async function uploadAccountFiles(reportId: string, files: File[]): Promise<AccountUploadResult> {
  const formData = new FormData()
  for (const f of files) formData.append('files', f)
  const res = await client.post(`/reports/${reportId}/account-files`, formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 300000,
  })
  return res.data
}

export async function listAccountFields(reportId: string): Promise<{ fields: AccountField[]; count: number }> {
  const res = await client.get(`/reports/${reportId}/account-fields`)
  return res.data
}

export async function clearAccountFields(reportId: string): Promise<{ success: boolean; deleted: number }> {
  const res = await client.delete(`/reports/${reportId}/account-fields`)
  return res.data
}
