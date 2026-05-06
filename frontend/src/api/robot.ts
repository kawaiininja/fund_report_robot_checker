/**
 * 审文对话接口
 * 阶段二：接入 SSE 流式
 */
import client from './client'

export interface RobotChatEvent {
  type: 'session' | 'thinking' | 'chunk' | 'done'
  data: any
}

export async function sendRobotMessage(
  sessionId: string | null,
  reportId: string | null,
  message: string,
  onEvent: (event: RobotChatEvent) => void,
): Promise<void> {
  const token = localStorage.getItem('access_token')

  const response = await fetch('/api/robot/chat', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    body: JSON.stringify({
      session_id: sessionId || undefined,
      report_id: reportId || undefined,
      message,
    }),
  })

  if (!response.ok) {
    throw new Error(`HTTP ${response.status}`)
  }

  const reader = response.body?.getReader()
  if (!reader) throw new Error('No response body')

  const decoder = new TextDecoder()
  let buffer = ''

  while (true) {
    const { done, value } = await reader.read()
    if (done) break

    buffer += decoder.decode(value, { stream: true })
    const lines = buffer.split('\n')
    buffer = lines.pop() || ''

    let currentEvent = ''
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
