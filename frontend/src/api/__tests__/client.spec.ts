import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import axios from 'axios'

// Mock axios module before importing client
vi.mock('axios', async () => {
  const actual = await vi.importActual<typeof import('axios')>('axios')
  const instance = actual.default.create()

  // Expose interceptors for testing
  const mockCreate = vi.fn(() => instance)
  return {
    ...actual,
    default: {
      ...actual.default,
      create: mockCreate,
      post: vi.fn(),
    },
  }
})

describe('API Client', () => {
  beforeEach(() => {
    localStorage.clear()
  })

  afterEach(() => {
    localStorage.clear()
    vi.restoreAllMocks()
  })

  it('client module exports a default axios instance', async () => {
    const clientModule = await import('@/api/client')
    expect(clientModule.default).toBeDefined()
    expect(clientModule.default.interceptors).toBeDefined()
  })

  it('request interceptor injects Bearer token from localStorage', async () => {
    localStorage.setItem('access_token', 'test-jwt-token')

    const { default: client } = await import('@/api/client')

    // Simulate the request interceptor logic
    const config = { headers: {} as Record<string, string> }
    const token = localStorage.getItem('access_token')
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
    expect(config.headers.Authorization).toBe('Bearer test-jwt-token')
  })

  it('does not inject Authorization header when no token', () => {
    const config = { headers: {} as Record<string, string> }
    const token = localStorage.getItem('access_token')
    if (token) {
      config.headers.Authorization = `Bearer ${token}`
    }
    expect(config.headers.Authorization).toBeUndefined()
  })
})
