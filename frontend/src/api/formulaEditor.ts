import client from './client'

export interface ValidateResult {
  valid: boolean
  error: string | null
  warnings: Array<Record<string, unknown>>
}

export interface BatchValidateItemResult extends ValidateResult {
  index: number
  rule_no: string
}

export interface BatchValidateResponse {
  total: number
  invalid_count: number
  results: BatchValidateItemResult[]
}

export interface DryRunResponse {
  report_id: string
  run_id: string
  formula: string
  status: string
  left_value: number | string | null
  right_value: number | string | null
  diff_value: number | string | null
  missing_fields: string[]
  message: string
}

export interface UfaField {
  category: string
  ufa_address: string
  label: string
  raw_value: string
  numeric_value: number | null
}

export async function validateFormula(formula: string, sheet = ''): Promise<ValidateResult> {
  const res = await client.post('/api/recon-rules/validate', { formula, sheet })
  return res.data
}

export async function batchValidate(
  items: Array<{ formula: string; rule_no?: string; sheet?: string }>,
): Promise<BatchValidateResponse> {
  const res = await client.post('/api/formula-editor/batch-validate', { items })
  return res.data
}

export async function dryRunFormula(reportId: string, formula: string, sheet = ''): Promise<DryRunResponse> {
  const res = await client.post('/api/formula-editor/dry-run', { report_id: reportId, formula, sheet })
  return res.data
}

export async function listUfaFields(reportId: string): Promise<UfaField[]> {
  const res = await client.get(`/api/reports/${reportId}/ufa-fields`)
  return res.data.fields
}
