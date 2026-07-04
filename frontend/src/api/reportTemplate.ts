/**
 * 证监会标准报告模板管理接口
 * 对接后端 /api/report-templates，直接读写文件系统
 */
import client from './client'

export interface ReportTemplate {
  filename: string
  type: string
  isReits: boolean
  size: string
  sizeBytes: number
  updatedAt: string
  updatedAtIso: string
  ext: string
}

export interface TemplateListResult {
  items: ReportTemplate[]
  total: number
}

/** 模板列表 */
export async function listReportTemplates(): Promise<TemplateListResult> {
  const res = await client.get('/report-templates')
  return res.data
}

/** 生成预览 URL（浏览器内嵌 PDF 预览，带 token 查询参数） */
export function getPreviewUrl(filename: string): string {
  const token = localStorage.getItem('access_token') || ''
  return `/api/report-templates/${encodeURIComponent(filename)}/preview?t=${encodeURIComponent(token)}`
}

/** 生成下载 URL */
export function getDownloadUrl(filename: string): string {
  return `/api/report-templates/${encodeURIComponent(filename)}/download`
}

/** 下载模板（带 JWT，触发浏览器下载） */
export async function downloadReportTemplate(filename: string): Promise<void> {
  const url = getDownloadUrl(filename)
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

/** 上传新模板 */
export async function uploadReportTemplate(file: File): Promise<{ message: string; filename: string; size: string }> {
  const formData = new FormData()
  formData.append('file', file)
  const res = await client.post('/report-templates/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 120000,
  })
  return res.data
}

/** 版本更新：替换已有模板 */
export async function replaceReportTemplate(filename: string, file: File): Promise<{ message: string; filename: string; size: string }> {
  const formData = new FormData()
  formData.append('file', file)
  const res = await client.put(`/report-templates/${encodeURIComponent(filename)}`, formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
    timeout: 120000,
  })
  return res.data
}

/** 删除模板 */
export async function deleteReportTemplate(filename: string): Promise<{ message: string; filename: string }> {
  const res = await client.delete(`/report-templates/${encodeURIComponent(filename)}`)
  return res.data
}
