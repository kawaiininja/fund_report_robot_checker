/**
 * 审文对话接口
 * 阶段二：接入 SSE 流式
 */
import client, { fetchWithAuth } from './client'

export interface SessionData {
  session_id: string
}

export interface ThinkingData {
  step: number
  label: string
  content: string
}

export interface ChunkData {
  content: string
}

export interface DoneData {
  session_id: string
}

export interface ToolCallData {
  tool: string
  arguments: Record<string, unknown>
  tool_call_id: string
}

export interface ChannelLStartedData {
  run_id: string
  skill_id: string
  skill_version_id: string
  mode: string
  report_id: string
}

export interface ChannelLProgressData {
  run_id: string
  done: number
  total: number
  message: string
}

export interface ChannelLDoneData {
  run_id: string
  status: 'succeeded' | 'partial' | 'failed' | 'cancelled'
  result_summary: Record<string, unknown>
}

export type RobotChatEventData =
  | SessionData
  | ThinkingData
  | ChunkData
  | DoneData
  | ToolCallData
  | ChannelLStartedData
  | ChannelLProgressData
  | ChannelLDoneData

export type RobotChatEvent =
  | { type: 'session'; data: SessionData }
  | { type: 'thinking'; data: ThinkingData }
  | { type: 'chunk'; data: ChunkData }
  | { type: 'done'; data: DoneData }
  | { type: 'tool_call'; data: ToolCallData }
  | { type: 'channel_l_started'; data: ChannelLStartedData }
  | { type: 'channel_l_progress'; data: ChannelLProgressData }
  | { type: 'channel_l_done'; data: ChannelLDoneData }

export interface RobotIssueStats {
  danger: number
  warning: number
  info: number
  skip: number
}

export async function sendRobotMessage(
  sessionId: string | null,
  reportId: string | null,
  message: string,
  onEvent: (event: RobotChatEvent) => void,
  signal?: AbortSignal,
  issueStats?: RobotIssueStats | null,
  issueId?: string | null,
): Promise<void> {
  // 原生 fetch 不走 axios 拦截器；用 fetchWithAuth 在 401 时刷新 token 并重试
  const response = await fetchWithAuth('/api/robot/chat', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
    },
    body: JSON.stringify({
      session_id: sessionId || undefined,
      report_id: reportId || undefined,
      message,
      issue_stats: issueStats || undefined,
      issue_id: issueId || undefined,
    }),
    signal,
  })

  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`)
  }

  const reader = response.body?.getReader()
  if (!reader) throw new Error('No response body')

  const decoder = new TextDecoder()
  let buffer = ''
  // event 名跨 read 保持：event:/data: 两行可能落在不同的流块中
  let currentEvent = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break

    buffer += decoder.decode(value, { stream: true })
    const lines = buffer.split('\n')
    buffer = lines.pop() || ''

    for (const line of lines) {
      if (line.startsWith('event: ')) {
        currentEvent = line.slice(7).trim()
      } else if (line.startsWith('data: ')) {
        const dataStr = line.slice(6)
        try {
          const data = JSON.parse(dataStr)
          onEvent({ type: currentEvent as RobotChatEvent['type'], data })
        } catch {
          // ignore parse errors
        }
      }
    }
  }
}

export async function getChatHistory(sessionId: string, limit: number = 20) {
  const res = await client.get(`/robot/history/${sessionId}`, { params: { limit } })
  return res.data
}

export interface RobotSession {
  session_id: string
  title: string
  last_active_at: string | null
  message_count: number
}

export async function getChatSessions(): Promise<{ sessions: RobotSession[] }> {
  const res = await client.get('/robot/sessions')
  return res.data
}

export async function deleteChatSession(
  sessionId: string,
): Promise<{ session_id: string; deleted: number }> {
  const res = await client.delete(`/robot/sessions/${sessionId}`)
  return res.data
}

export interface DiaryEntry {
  time: string
  content: string
  thinking: string
}

export async function getRobotDiary(): Promise<DiaryEntry[]> {
  const res = await client.get('/robot/diary')
  return res.data.entries || []
}
