/**
 * 字典管理接口
 */
import client from './client'

export interface DictionaryItem {
  id: string
  dict_type: string
  code: string
  label: string
  sort_order: number
  is_active: boolean
  created_at?: string
  updated_at?: string
}

export interface DictionaryCreatePayload {
  dict_type: string
  code: string
  label: string
  sort_order?: number
  is_active?: boolean
}

export interface DictionaryUpdatePayload {
  code?: string
  label?: string
  sort_order?: number
  is_active?: boolean
}

export async function listDictionary(params?: { dictType?: string; isActive?: boolean }): Promise<DictionaryItem[]> {
  const queryParams: any = {}
  if (params?.dictType) queryParams.dict_type = params.dictType
  if (params?.isActive !== undefined) queryParams.is_active = params.isActive
  const res = await client.get('/dictionary', { params: queryParams })
  return res.data
}

export async function createDictionary(payload: DictionaryCreatePayload): Promise<DictionaryItem> {
  const res = await client.post('/dictionary', payload)
  return res.data
}

export async function updateDictionary(id: string, payload: DictionaryUpdatePayload): Promise<DictionaryItem> {
  const res = await client.put(`/dictionary/${id}`, payload)
  return res.data
}

export async function deleteDictionary(id: string): Promise<{ status: string; id: string }> {
  const res = await client.delete(`/dictionary/${id}`)
  return res.data
}
