import { describe, it, expect, beforeEach, vi } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

// Mock the auth API module
vi.mock('@/api/auth', () => ({
  login: vi.fn(),
  logout: vi.fn(),
  getCurrentUser: vi.fn(),
}))

vi.mock('@/api/report', () => ({
  listReports: vi.fn(),
}))

vi.mock('@/api/scanner', () => ({
  getScannerStatus: vi.fn(),
}))

import { useAppStore } from '@/stores/app'
import { getCurrentUser as mockGetCurrentUser, login as mockLogin } from '@/api/auth'
import { listReports as mockListReports } from '@/api/report'

describe('useAppStore', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    vi.clearAllMocks()
  })

  it('initial state: not logged in, no user', () => {
    const store = useAppStore()
    expect(store.isLoggedIn).toBe(false)
    expect(store.currentUser).toBeNull()
  })

  it('setUser updates currentUser and isLoggedIn', () => {
    const store = useAppStore()
    store.setUser({
      id: '1',
      username: 'admin',
      displayName: 'Admin',
      role: 'admin',
    })
    expect(store.currentUser?.username).toBe('admin')
    expect(store.isLoggedIn).toBe(true)
  })

  it('login calls API and sets user', async () => {
    const mockResponse = {
      accessToken: 'at',
      refreshToken: 'rt',
      tokenType: 'bearer',
      expiresIn: 900,
      user: { id: '1', username: 'tester', displayName: 'T', role: 'admin' },
    }
    vi.mocked(mockLogin).mockResolvedValue(mockResponse)
    vi.mocked(mockListReports).mockResolvedValue({ total: 0, page: 1, pageSize: 1, items: [] })

    const store = useAppStore()
    await store.login('tester', 'pass')

    expect(mockLogin).toHaveBeenCalledWith('tester', 'pass')
    expect(store.currentUser?.username).toBe('tester')
    expect(store.isLoggedIn).toBe(true)
  })

  it('logout clears user state', () => {
    const store = useAppStore()
    store.setUser({ id: '1', username: 'a', displayName: 'A', role: 'admin' })
    store.auditingCount = 3
    store.logout()
    expect(store.currentUser).toBeNull()
    expect(store.isLoggedIn).toBe(false)
    expect(store.auditingCount).toBe(0)
  })

  it('toggleRobotChat toggles state', () => {
    const store = useAppStore()
    expect(store.robotChatOpen).toBe(false)
    store.toggleRobotChat()
    expect(store.robotChatOpen).toBe(true)
    store.toggleRobotChat()
    expect(store.robotChatOpen).toBe(false)
  })

  it('navItems contains expected routes', () => {
    const store = useAppStore()
    const paths = store.navItems.map(n => n.path)
    expect(paths).toContain('/dashboard')
    expect(paths).toContain('/audit')
    expect(paths).toContain('/admin')
  })

  it('toggleSidebar toggles collapsed state', () => {
    const store = useAppStore()
    expect(store.sidebarCollapsed).toBe(false)
    store.toggleSidebar()
    expect(store.sidebarCollapsed).toBe(true)
    store.toggleSidebar()
    expect(store.sidebarCollapsed).toBe(false)
  })

  it('setSidebarCollapsed updates collapsed state directly', () => {
    const store = useAppStore()
    store.setSidebarCollapsed(true)
    expect(store.sidebarCollapsed).toBe(true)
    store.setSidebarCollapsed(false)
    expect(store.sidebarCollapsed).toBe(false)
  })

  it('refreshAuditingCount updates count when logged in', async () => {
    vi.mocked(mockListReports).mockResolvedValue({
      total: 2,
      page: 1,
      pageSize: 1,
      items: [],
    })
    const store = useAppStore()
    store.setUser({ id: '1', username: 'a', displayName: 'A', role: 'admin' })

    await store.refreshAuditingCount()

    expect(mockListReports).toHaveBeenCalledWith({
      status: '待提取,待审核,审核中',
      page: 1,
      pageSize: 1,
    })
    expect(store.auditingCount).toBe(2)
  })

  it('refreshAuditingCount skips API and clears when logged out', async () => {
    const store = useAppStore()
    store.auditingCount = 5

    await store.refreshAuditingCount()

    expect(mockListReports).not.toHaveBeenCalled()
    expect(store.auditingCount).toBe(0)
  })

  it('concurrent initUser calls share one in-flight getCurrentUser request', async () => {
    localStorage.setItem('access_token', 'valid-token')
    let resolveUser!: (value: any) => void
    vi.mocked(mockGetCurrentUser).mockImplementation(
      () => new Promise((resolve) => { resolveUser = resolve }),
    )
    vi.mocked(mockListReports).mockResolvedValue({ total: 0, page: 1, pageSize: 1, items: [] })

    const store = useAppStore()
    const p1 = store.initUser()
    const p2 = store.initUser()

    expect(mockGetCurrentUser).toHaveBeenCalledTimes(1)
    resolveUser({ id: '1', username: 'admin', display_name: 'Admin', role: 'admin' })
    await Promise.all([p1, p2])
    expect(store.currentUser?.role).toBe('admin')
  })
})
