import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

vi.mock('axios', async () => {
  const actual = await vi.importActual<typeof import('axios')>('axios')
  const instance = actual.default.create()
  return {
    ...actual,
    default: {
      ...actual.default,
      create: vi.fn(() => instance),
      post: vi.fn(),
    },
  }
})

describe('fetchWithAuth', () => {
  const originalFetch = globalThis.fetch

  beforeEach(() => {
    localStorage.clear()
    vi.resetModules()
  })

  afterEach(() => {
    localStorage.clear()
    globalThis.fetch = originalFetch
    vi.restoreAllMocks()
  })

  it('injects Bearer token from localStorage', async () => {
    localStorage.setItem('access_token', 'access-abc')
    const fetchMock = vi.fn().mockResolvedValue(new Response('ok', { status: 200 }))
    globalThis.fetch = fetchMock

    const { fetchWithAuth } = await import('@/api/client')
    await fetchWithAuth('/api/robot/chat', { method: 'POST' })

    expect(fetchMock).toHaveBeenCalledTimes(1)
    const headers = fetchMock.mock.calls[0][1].headers as Headers
    expect(headers.get('Authorization')).toBe('Bearer access-abc')
  })

  it('refreshes token and retries once on 401', async () => {
    localStorage.setItem('access_token', 'expired')
    localStorage.setItem('refresh_token', 'refresh-xyz')

    const fetchMock = vi
      .fn()
      .mockResolvedValueOnce(new Response('unauthorized', { status: 401 }))
      .mockResolvedValueOnce(new Response('ok', { status: 200 }))
    globalThis.fetch = fetchMock

    const axios = await import('axios')
    vi.mocked(axios.default.post).mockResolvedValue({
      data: {
        access_token: 'access-new',
        refresh_token: 'refresh-new',
      },
    })

    const { fetchWithAuth } = await import('@/api/client')
    const res = await fetchWithAuth('/api/robot/chat', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: '{}',
    })

    expect(res.status).toBe(200)
    expect(fetchMock).toHaveBeenCalledTimes(2)
    expect(localStorage.getItem('access_token')).toBe('access-new')
    const retryHeaders = fetchMock.mock.calls[1][1].headers as Headers
    expect(retryHeaders.get('Authorization')).toBe('Bearer access-new')
  })
})
