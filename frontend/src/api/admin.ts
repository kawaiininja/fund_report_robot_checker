/**
 * 系统管理接口
 */
import client from './client'

export async function listUsers(params?: { page?: number; pageSize?: number }) {
  const queryParams: any = {}
  if (params?.page) queryParams.page = params.page
  if (params?.pageSize) queryParams.page_size = params.pageSize
  const res = await client.get('/admin/users', { params: queryParams })
  return res.data
}

export interface UserUpdatePayload {
  username?: string
  display_name?: string
  role?: string
  is_active?: boolean
}

export interface UserUpdateResponse {
  id: string
  username: string
  display_name: string
  role: string
  is_active: boolean
}

export async function updateUser(userId: string, payload: UserUpdatePayload): Promise<UserUpdateResponse> {
  const res = await client.put(`/admin/users/${userId}`, payload)
  return res.data
}

export async function listAuditLogs(params?: { userId?: string; action?: string; page?: number; pageSize?: number }) {
  const queryParams: any = {}
  if (params?.userId) queryParams.user_id = params.userId
  if (params?.action) queryParams.action = params.action
  if (params?.page) queryParams.page = params.page
  if (params?.pageSize) queryParams.page_size = params.pageSize
  const res = await client.get('/admin/audit-logs', { params: queryParams })
  return res.data
}

export async function getSystemConfig(key?: string) {
  const queryParams: any = {}
  if (key) queryParams.key = key
  const res = await client.get('/admin/system-config', { params: queryParams })
  return res.data
}

export async function updateSystemConfig(configs: { key: string; value: string; description?: string }[]) {
  const res = await client.post('/admin/system-config', configs)
  return res.data
}
