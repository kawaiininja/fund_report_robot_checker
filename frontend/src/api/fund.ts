/**
 * 基金产品管理接口
 */
import client from './client'

export interface FundItem {
  id: string
  code: string
  name: string
  type: string | null
  stage: string | null
  established_date: string | null
  last_operation_date: string | null
  created_at: string | null
  updated_at: string | null
}

export interface FundListResult {
  total: number
  page: number
  page_size: number
  items: FundItem[]
}

export interface FundFilters {
  types: string[]
  stages: string[]
}

export interface FundImportResult {
  success: boolean
  created: number
  updated: number
  skipped: number
  total_processed: number
}

export async function listFunds(params?: {
  search?: string
  type?: string
  stage?: string
  page?: number
  pageSize?: number
}): Promise<FundListResult> {
  const queryParams: any = {}
  if (params?.search) queryParams.search = params.search
  if (params?.type) queryParams.type = params.type
  if (params?.stage) queryParams.stage = params.stage
  if (params?.page) queryParams.page = params.page
  if (params?.pageSize) queryParams.page_size = params.pageSize
  const res = await client.get('/funds', { params: queryParams })
  return res.data
}

export async function getFundFilters(): Promise<FundFilters> {
  const res = await client.get('/funds/filters')
  return res.data
}

export async function createFund(data: {
  code: string
  name: string
  type?: string | null
  stage?: string | null
  established_date?: string | null
  last_operation_date?: string | null
}): Promise<FundItem> {
  const res = await client.post('/funds', data)
  return res.data
}

export async function updateFund(
  fundId: string,
  data: {
    code?: string
    name?: string
    type?: string | null
    stage?: string | null
    established_date?: string | null
    last_operation_date?: string | null
  },
): Promise<FundItem> {
  const res = await client.put(`/funds/${fundId}`, data)
  return res.data
}

export async function deleteFund(fundId: string): Promise<any> {
  const res = await client.delete(`/funds/${fundId}`)
  return res.data
}

export async function importFunds(file: File): Promise<FundImportResult> {
  const formData = new FormData()
  formData.append('file', file)
  const res = await client.post('/funds/import', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 120000,
  })
  return res.data
}
