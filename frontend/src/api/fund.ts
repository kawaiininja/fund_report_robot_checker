/**
 * 基金产品管理接口
 */
import client from './client'

export interface FundItem {
  id: string
  code: string
  name: string
  type: string | null
  created_at: string | null
  updated_at: string | null
}

export interface FundListResult {
  total: number
  page: number
  page_size: number
  items: FundItem[]
}

export async function listFunds(params?: {
  search?: string
  page?: number
  pageSize?: number
}): Promise<FundListResult> {
  const queryParams: any = {}
  if (params?.search) queryParams.search = params.search
  if (params?.page) queryParams.page = params.page
  if (params?.pageSize) queryParams.page_size = params.pageSize
  const res = await client.get('/funds', { params: queryParams })
  return res.data
}

export async function createFund(data: {
  code: string
  name: string
  type?: string | null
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
  },
): Promise<FundItem> {
  const res = await client.put(`/funds/${fundId}`, data)
  return res.data
}

export async function deleteFund(fundId: string): Promise<any> {
  const res = await client.delete(`/funds/${fundId}`)
  return res.data
}
