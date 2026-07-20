/**
 * 历史问题库管理接口
 * 对接后端 /api/issue-library，直接读写文件系统
 */
import client from './client'

export interface IssueDocument {
  filename: string
  type: string
  size: string
  sizeBytes: number
  updatedAt: string
  updatedAtIso: string
  ext: string
}

export interface IssueListResult {
  items: IssueDocument[]
  total: number
}

/** 问题库文档列表 */
export async function listIssues(): Promise<IssueListResult> {
  const res = await client.get('/issue-library')
  return res.data
}

/** @deprecated 使用 getIssuePreviewBlobUrl；query token 已移除 */
export function getIssuePreviewUrl(_filename: string): string {
  throw new Error('getIssuePreviewUrl 已废弃，请使用 getIssuePreviewBlobUrl')
}

/** 通过 Authorization 拉取预览并返回 blob object URL */
export async function getIssuePreviewBlobUrl(filename: string): Promise<string> {
  const token = localStorage.getItem('access_token') || ''
  const res = await fetch(
    `/api/issue-library/${encodeURIComponent(filename)}/preview`,
    { headers: { Authorization: `Bearer ${token}` } },
  )
  if (!res.ok) throw new Error('预览失败')
  const blob = await res.blob()
  return URL.createObjectURL(blob)
}

/** 下载问题库文档（带 JWT，触发浏览器下载） */
export async function downloadIssue(filename: string): Promise<void> {
  const url = `/api/issue-library/${encodeURIComponent(filename)}/download`
  const token = localStorage.getItem('access_token') || ''
  const res = await fetch(url, {
    headers: { Authorization: `Bearer ${token}` },
  })
  if (!res.ok) throw new Error('下载失败')
  const blob = await res.blob()
  const link = document.createElement('a')
  link.href = URL.createObjectURL(blob)
  link.download = filename
  document.body.appendChild(link)
  link.click()
  document.body.removeChild(link)
  URL.revokeObjectURL(link.href)
}

/** 上传问题库文档 */
export async function uploadIssue(file: File): Promise<{ message: string; filename: string; size: string }> {
  const formData = new FormData()
  formData.append('file', file)
  const res = await client.post('/issue-library/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 120000,
  })
  return res.data
}

/** 删除问题库文档 */
export async function deleteIssue(filename: string): Promise<{ message: string; filename: string }> {
  const res = await client.delete(`/api/issue-library/${encodeURIComponent(filename)}`)
  return res.data
}
