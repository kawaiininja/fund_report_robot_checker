/**
 * 记忆模块 API 客户端
 * 后端 snake_case 直传（字段直接用于展示，不做 camelCase 映射）。
 */
import client from './client'

export type MemoryState = 'pending' | 'confirmed' | 'archived'
export type MemoryScope = 'chat' | 'text_audit' | 'channel_l'

export interface MemoryItem {
  name: string
  title: string
  tags: string[]
  scopes: MemoryScope[]
  source: { type?: string; ref?: string }
  created_at: string
  confirmed_by: string
  updated_at: string
  state?: MemoryState
}

export interface MemoryDetail extends MemoryItem {
  content: string
}

export interface MemoryPayload {
  title: string
  tags: string[]
  scopes: MemoryScope[]
  content: string
}

export async function listMemories(state: MemoryState): Promise<{ items: MemoryItem[]; total: number }> {
  const res = await client.get('/memory', { params: { state } })
  return res.data
}

export async function getMemory(name: string): Promise<MemoryDetail> {
  const res = await client.get(`/memory/${encodeURIComponent(name)}`)
  return res.data
}

export async function createMemory(payload: MemoryPayload): Promise<{ name: string }> {
  const res = await client.post('/memory', payload)
  return res.data
}

export async function updateMemory(name: string, payload: MemoryPayload): Promise<{ name: string }> {
  const res = await client.put(`/memory/${encodeURIComponent(name)}`, payload)
  return res.data
}

export async function confirmMemory(name: string): Promise<{ name: string }> {
  const res = await client.post(`/memory/${encodeURIComponent(name)}/confirm`)
  return res.data
}

export async function archiveMemory(name: string): Promise<{ name: string }> {
  const res = await client.post(`/memory/${encodeURIComponent(name)}/archive`)
  return res.data
}

export async function deleteMemory(name: string): Promise<{ name: string }> {
  const res = await client.delete(`/memory/${encodeURIComponent(name)}`)
  return res.data
}

export async function proposeFromChat(sessionId: string): Promise<{ proposed: boolean; name: string | null }> {
  const res = await client.post('/memory/propose/chat', { session_id: sessionId })
  return res.data
}
