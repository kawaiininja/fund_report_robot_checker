import { describe, it, expect, vi, beforeEach } from 'vitest'
import { sendRobotMessage } from '../robot'
import type { RobotChatEvent } from '../robot'

vi.mock('../client', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    delete: vi.fn(),
  },
  fetchWithAuth: vi.fn(),
}))

import { fetchWithAuth } from '../client'

function sseResponse(text: string): Response {
  const encoder = new TextEncoder()
  return {
    ok: true,
    body: new ReadableStream({
      start(controller) {
        controller.enqueue(encoder.encode(text))
        controller.close()
      },
    }),
  } as unknown as Response
}

function sse(events: Array<[string, unknown]>): string {
  return events.map(([t, d]) => `event: ${t}\ndata: ${JSON.stringify(d)}\n\n`).join('')
}

async function collect(text: string): Promise<RobotChatEvent[]> {
  vi.mocked(fetchWithAuth).mockResolvedValueOnce(sseResponse(text))
  const events: RobotChatEvent[] = []
  await sendRobotMessage(null, null, 'msg', (e) => events.push(e))
  return events
}

describe('sendRobotMessage SSE parser', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('yields existing event types unchanged (byte-compatible)', async () => {
    const events = await collect(
      sse([
        ['session', { session_id: 's1' }],
        ['thinking', { step: 1, label: '语义理解', content: '...' }],
        ['chunk', { content: '你好' }],
        ['done', { session_id: 's1' }],
      ]),
    )
    expect(events.map((e) => e.type)).toEqual(['session', 'thinking', 'chunk', 'done'])
    expect(events[0]).toEqual({ type: 'session', data: { session_id: 's1' } })
    expect(events[2]).toEqual({ type: 'chunk', data: { content: '你好' } })
  })

  it('yields tool_call with typed data', async () => {
    const events = await collect(
      sse([
        ['tool_call', { tool: 'start_channel_l_run', arguments: { skill_id: 'sk1', report_id: 'r1' }, tool_call_id: 'tc1' }],
      ]),
    )
    expect(events).toHaveLength(1)
    const evt = events[0]
    expect(evt.type).toBe('tool_call')
    if (evt.type === 'tool_call') {
      expect(evt.data.tool).toBe('start_channel_l_run')
      expect(evt.data.arguments).toEqual({ skill_id: 'sk1', report_id: 'r1' })
      expect(evt.data.tool_call_id).toBe('tc1')
    }
  })

  it('yields channel_l_started / progress / done with typed data', async () => {
    const events = await collect(
      sse([
        ['channel_l_started', { run_id: 'run1', skill_id: 'sk1', skill_version_id: 'v1', mode: 'filter', report_id: 'r1' }],
        ['channel_l_progress', { run_id: 'run1', done: 1, total: 3, message: 'running' }],
        ['channel_l_done', { run_id: 'run1', status: 'succeeded', result_summary: { confirmed: 2 } }],
      ]),
    )
    expect(events.map((e) => e.type)).toEqual([
      'channel_l_started',
      'channel_l_progress',
      'channel_l_done',
    ])
    const [started, progress, done] = events
    if (started.type === 'channel_l_started') {
      expect(started.data.run_id).toBe('run1')
      expect(started.data.mode).toBe('filter')
      expect(started.data.skill_version_id).toBe('v1')
    }
    if (progress.type === 'channel_l_progress') {
      expect(progress.data.done).toBe(1)
      expect(progress.data.total).toBe(3)
      expect(progress.data.message).toBe('running')
    }
    if (done.type === 'channel_l_done') {
      expect(done.data.status).toBe('succeeded')
      expect(done.data.result_summary).toEqual({ confirmed: 2 })
    }
  })

  it('passes unknown events through (old-client compat)', async () => {
    const events = await collect(
      sse([
        ['future_event', { foo: 'bar' }],
        ['chunk', { content: 'ok' }],
      ]),
    )
    expect(events).toHaveLength(2)
    expect(events[0]).toEqual({ type: 'future_event', data: { foo: 'bar' } })
    expect(events[1].type).toBe('chunk')
  })

  it('handles SSE lines split across stream reads', async () => {
    const full = sse([
      ['channel_l_progress', { run_id: 'run1', done: 2, total: 5, message: 'running' }],
      ['done', { session_id: 's1' }],
    ])
    const encoder = new TextEncoder()
    const cut = Math.floor(full.length / 2)
    const response = {
      ok: true,
      body: new ReadableStream({
        start(controller) {
          controller.enqueue(encoder.encode(full.slice(0, cut)))
          controller.enqueue(encoder.encode(full.slice(cut)))
          controller.close()
        },
      }),
    } as unknown as Response
    vi.mocked(fetchWithAuth).mockResolvedValueOnce(response)

    const events: RobotChatEvent[] = []
    await sendRobotMessage(null, null, 'msg', (e) => events.push(e))
    expect(events.map((e) => e.type)).toEqual(['channel_l_progress', 'done'])
    if (events[0].type === 'channel_l_progress') {
      expect(events[0].data.done).toBe(2)
      expect(events[0].data.total).toBe(5)
    }
  })
})
