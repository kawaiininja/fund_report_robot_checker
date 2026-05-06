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

export async function listAuditLogs(params?: { userId?: string; action?: string; page?: number; pageSize?: number }) {
  const queryParams: any = {}
  if (params?.userId) queryParams.user_id = params.userId
  if (params?.action) queryParams.action = params.action
  if (params?.page) queryParams.page = params.page
  if (params?.pageSize) queryParams.page_size = params.pageSize
  const res = await client.get('/admin/audit-logs', { params: queryParams })
  return res.data
}
