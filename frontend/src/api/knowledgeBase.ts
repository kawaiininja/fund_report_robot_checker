/**
 * 知识库管理接口
 *
 * 当前实现：localStorage 持久化 + 模拟异步延迟，
 * 数据结构与调用方式与后端 REST API 对齐，
 * 后续接入真实后端时仅需替换函数体为 client 调用。
 */
import client from './client'

// ---- 类型定义 ----
export interface KnowledgeBase {
  id: string
  name: string
  description: string
  category: string
  status: 'active' | 'inactive' | 'building'
  documentCount: number
  updatedAt: string
  createdAt: string
}

export interface KnowledgeBaseListResult {
  total: number
  page: number
  page_size: number
  items: KnowledgeBase[]
}

export interface KnowledgeBaseFilters {
  categories: string[]
  statuses: string[]
}

export interface KnowledgeBasePayload {
  name: string
  description: string
  category: string
  status: 'active' | 'inactive' | 'building'
}

// ---- localStorage 持久化层 ----
const STORAGE_KEY = 'kb_mock_data'

const CATEGORIES = ['法规库', '规则库', '案例库', '模板库', '术语库', '培训资料']

const SEED_DATA: KnowledgeBase[] = [
  {
    id: 'kb-001',
    name: '公募基金法规库',
    description: '收录证监会、基金业协会发布的最新法规及规范性文件，覆盖募集、运作、信息披露全流程。',
    category: '法规库',
    status: 'active',
    documentCount: 326,
    updatedAt: '2026-06-28 14:20',
    createdAt: '2026-01-15 09:00',
  },
  {
    id: 'kb-002',
    name: '定期报告披露规则库',
    description: '基金季报、半年报、年报披露格式准则与审核要点，含 XBRL 标注规范。',
    category: '规则库',
    status: 'active',
    documentCount: 84,
    updatedAt: '2026-06-30 10:15',
    createdAt: '2026-02-01 11:30',
  },
  {
    id: 'kb-003',
    name: '审核问题案例库',
    description: '历史审核中发现的高频错误案例及修复建议，按问题类型与基金类型分类索引。',
    category: '案例库',
    status: 'active',
    documentCount: 512,
    updatedAt: '2026-06-25 16:40',
    createdAt: '2026-01-20 14:00',
  },
  {
    id: 'kb-004',
    name: '报告附注模板库',
    description: '各类基金财务报表附注标准模板，支持自动填充与差异比对。',
    category: '模板库',
    status: 'building',
    documentCount: 47,
    updatedAt: '2026-06-20 09:30',
    createdAt: '2026-03-10 10:00',
  },
  {
    id: 'kb-005',
    name: '基金会计术语库',
    description: '基金行业专有名词、会计科目释义及中英对照，审核时自动术语标注。',
    category: '术语库',
    status: 'active',
    documentCount: 1280,
    updatedAt: '2026-06-18 11:00',
    createdAt: '2026-01-05 08:30',
  },
  {
    id: 'kb-006',
    name: '新员工审核培训资料',
    description: '数字员工操作手册、审核流程培训视频及考核题库。',
    category: '培训资料',
    status: 'inactive',
    documentCount: 23,
    updatedAt: '2026-05-10 15:00',
    createdAt: '2026-04-01 09:00',
  },
]

function loadFromStorage(): KnowledgeBase[] {
  try {
    const raw = localStorage.getItem(STORAGE_KEY)
    if (raw) return JSON.parse(raw)
  } catch {
    // 解析失败则重新播种
  }
  localStorage.setItem(STORAGE_KEY, JSON.stringify(SEED_DATA))
  return [...SEED_DATA]
}

function saveToStorage(items: KnowledgeBase[]): void {
  localStorage.setItem(STORAGE_KEY, JSON.stringify(items))
}

function genId(): string {
  return 'kb-' + Date.now().toString(36) + Math.random().toString(36).slice(2, 6)
}

function nowStr(): string {
  const d = new Date()
  const pad = (n: number) => String(n).padStart(2, '0')
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`
}

/** 模拟异步延迟，展示加载态 */
function delay(ms = 300): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms))
}

// ---- 对外 API（与后端 REST 接口签名对齐）----

export async function listKnowledgeBases(params?: {
  search?: string
  category?: string
  status?: string
  page?: number
  pageSize?: number
}): Promise<KnowledgeBaseListResult> {
  await delay()
  const all = loadFromStorage()
  let filtered = [...all]

  if (params?.search) {
    const kw = params.search.toLowerCase()
    filtered = filtered.filter(
      (kb) => kb.name.toLowerCase().includes(kw) || kb.description.toLowerCase().includes(kw),
    )
  }
  if (params?.category) {
    filtered = filtered.filter((kb) => kb.category === params.category)
  }
  if (params?.status) {
    filtered = filtered.filter((kb) => kb.status === params.status)
  }

  const total = filtered.length
  const page = params?.page ?? 1
  const pageSize = params?.pageSize ?? 10
  const start = (page - 1) * pageSize
  const items = filtered.slice(start, start + pageSize)

  return { total, page, page_size: pageSize, items }
}

export async function getKnowledgeBaseFilters(): Promise<KnowledgeBaseFilters> {
  await delay(150)
  return {
    categories: [...CATEGORIES],
    statuses: ['active', 'inactive', 'building'],
  }
}

export async function createKnowledgeBase(data: KnowledgeBasePayload): Promise<KnowledgeBase> {
  await delay()
  const all = loadFromStorage()
  const kb: KnowledgeBase = {
    id: genId(),
    name: data.name,
    description: data.description,
    category: data.category,
    status: data.status,
    documentCount: 0,
    updatedAt: nowStr(),
    createdAt: nowStr(),
  }
  all.unshift(kb)
  saveToStorage(all)
  return kb
}

export async function updateKnowledgeBase(
  id: string,
  data: Partial<KnowledgeBasePayload>,
): Promise<KnowledgeBase> {
  await delay()
  const all = loadFromStorage()
  const idx = all.findIndex((kb) => kb.id === id)
  if (idx === -1) throw new Error('知识库不存在')
  all[idx] = {
    ...all[idx],
    ...data,
    updatedAt: nowStr(),
  } as KnowledgeBase
  saveToStorage(all)
  return all[idx]
}

export async function deleteKnowledgeBase(id: string): Promise<{ success: boolean }> {
  await delay()
  const all = loadFromStorage()
  const filtered = all.filter((kb) => kb.id !== id)
  saveToStorage(filtered)
  return { success: true }
}

// 真实后端接入时取消注释即可切换
// export async function listKnowledgeBases(params?: {...}): Promise<KnowledgeBaseListResult> {
//   const res = await client.get('/knowledge-bases', { params })
//   return res.data
// }
// export async function createKnowledgeBase(data: KnowledgeBasePayload): Promise<KnowledgeBase> {
//   const res = await client.post('/knowledge-bases', data)
//   return res.data
// }
// export async function updateKnowledgeBase(id: string, data: Partial<KnowledgeBasePayload>): Promise<KnowledgeBase> {
//   const res = await client.put(`/knowledge-bases/${id}`, data)
//   return res.data
// }
// export async function deleteKnowledgeBase(id: string): Promise<any> {
//   const res = await client.delete(`/knowledge-bases/${id}`)
//   return res.data
// }
// export async function getKnowledgeBaseFilters(): Promise<KnowledgeBaseFilters> {
//   const res = await client.get('/knowledge-bases/filters')
//   return res.data
// }

export { client }
