import { beforeEach, describe, expect, it, vi } from 'vitest'
import { createPinia, setActivePinia } from 'pinia'

vi.mock('@/views/LoginView.vue', () => ({ default: { template: '<div />' } }))
vi.mock('@/views/DashboardView.vue', () => ({ default: { template: '<div />' } }))
vi.mock('@/views/AuditWorkbenchView.vue', () => ({ default: { template: '<div />' } }))
vi.mock('@/views/ReportsView.vue', () => ({ default: { template: '<div />' } }))
vi.mock('@/views/AdminView.vue', () => ({ default: { template: '<div />' } }))
vi.mock('@/views/CapabilityCenterView.vue', () => ({ default: { template: '<div />' } }))
vi.mock('@/api/auth', () => ({
  login: vi.fn(),
  logout: vi.fn(),
  getCurrentUser: vi.fn(),
}))
vi.mock('@/api/report', () => ({
  listReports: vi.fn().mockResolvedValue({ total: 0, page: 1, pageSize: 1, items: [] }),
}))
vi.mock('@/api/scanner', () => ({
  getScannerStatus: vi.fn().mockResolvedValue({ running: false }),
}))

import router from '../index'
import { getCurrentUser } from '@/api/auth'

function toBase64Url(str: string): string {
  return btoa(str).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '')
}

function jwtWithExp(expSeconds: number, extra: Record<string, unknown> = {}): string {
  const header = toBase64Url(JSON.stringify({ alg: 'HS256', typ: 'JWT' }))
  const payload = toBase64Url(JSON.stringify({ sub: 'reviewer', exp: expSeconds, ...extra }))
  return `${header}.${payload}.signature`
}

const futureExp = () => Math.floor(Date.now() / 1000) + 3600
const pastExp = () => Math.floor(Date.now() / 1000) - 3600

beforeEach(async () => {
  localStorage.clear()
  vi.clearAllMocks()
  setActivePinia(undefined as any)
  await router.push('/login')
})

describe('路由守卫：已登录访问 /login 回跳', () => {
  it.each([
    ['/audit/r1?issueId=i1', '/audit/r1?issueId=i1'],
    ['//evil.com', '/dashboard'],
    ['/%5cevil.com', '/dashboard'],
    ['/a/..//evil.com', '/dashboard'],
    ['/login?redirect=/audit/r1', '/dashboard'],
    ['/LOGIN', '/dashboard'],
  ])('有效 token 时 redirect=%s 经 sanitizeInternalRedirect 落到 %s', async (redirect, expected) => {
    localStorage.setItem('access_token', jwtWithExp(futureExp()))
    await router.push({ path: '/login', query: { redirect } })
    expect(router.currentRoute.value.fullPath).toBe(expected)
  })

  it('base64url payload 含 - / _ 且未过期时不被误判为过期', async () => {
    // 构造 base64url 编码后包含 '-' 与 '_' 且无 '=' 填充的合法 JWT payload
    const token = jwtWithExp(futureExp(), { marker: '>>>???' })
    expect(token.split('.')[1]).toMatch(/[-_]/)
    localStorage.setItem('access_token', token)
    await router.push('/reports')
    expect(router.currentRoute.value.fullPath).toBe('/reports')
    expect(localStorage.getItem('access_token')).toBe(token)
  })
})

describe('路由守卫：角色受保护路由冷加载（/admin /capabilities）', () => {
  it('有效 token 且 currentUser 为空时先 await initUser：admin 正常直达 /admin 无无限重定向', async () => {
    setActivePinia(createPinia())
    localStorage.setItem('access_token', jwtWithExp(futureExp()))
    vi.mocked(getCurrentUser).mockResolvedValue({
      id: 'u1', username: 'admin', display_name: 'Admin', role: 'admin',
    })

    await router.push('/admin')
    expect(router.currentRoute.value.fullPath).toBe('/admin')
    expect(getCurrentUser).toHaveBeenCalledTimes(1)
  })

  it('有效 token 且 initUser 返回非 admin 角色时跳回 /dashboard', async () => {
    setActivePinia(createPinia())
    localStorage.setItem('access_token', jwtWithExp(futureExp()))
    vi.mocked(getCurrentUser).mockResolvedValue({
      id: 'u2', username: 'auditor', display_name: 'Auditor', role: 'auditor',
    })

    await router.push('/capabilities')
    expect(router.currentRoute.value.fullPath).toBe('/dashboard')
  })

  it('有效 token 但 initUser 鉴权失败清 token 后落到 /login?redirect=/admin 且不死循环', async () => {
    setActivePinia(createPinia())
    localStorage.setItem('access_token', jwtWithExp(futureExp()))
    localStorage.setItem('refresh_token', 'rt-1')
    vi.mocked(getCurrentUser).mockRejectedValue(new Error('401 Unauthorized'))

    await router.push('/admin')
    expect(router.currentRoute.value.path).toBe('/login')
    expect(router.currentRoute.value.query.redirect).toBe('/admin')
    expect(localStorage.getItem('access_token')).toBeNull()
  })

  it('Pinia 未初始化（catch 分支）但存在有效 token 时安全降级到 /dashboard 不成环', async () => {
    setActivePinia(undefined as any)
    localStorage.setItem('access_token', jwtWithExp(futureExp()))

    await router.push('/admin')
    expect(router.currentRoute.value.fullPath).toBe('/dashboard')
  })
})

describe('路由守卫：过期 token 走未登录路径', () => {
  it('过期 token 访问 /login 不回跳首页', async () => {
    localStorage.setItem('access_token', jwtWithExp(pastExp()))
    await router.push({ path: '/login', query: { redirect: '/audit/r1?issueId=i1' } })
    expect(router.currentRoute.value.path).toBe('/login')
    expect(router.currentRoute.value.query.redirect).toBe('/audit/r1?issueId=i1')
  })

  it('过期 token 访问受保护路由时清除 token 并以 redirect 回到登录页', async () => {
    localStorage.setItem('access_token', jwtWithExp(pastExp()))
    localStorage.setItem('refresh_token', 'refresh-1')
    await router.push('/audit/r1?issueId=i1')
    expect(router.currentRoute.value.path).toBe('/login')
    expect(router.currentRoute.value.query.redirect).toBe('/audit/r1?issueId=i1')
    expect(localStorage.getItem('access_token')).toBeNull()
    expect(localStorage.getItem('refresh_token')).toBeNull()
  })

  it('无 token 访问受保护路由时带上 redirect 回到登录页', async () => {
    await router.push('/reports')
    expect(router.currentRoute.value.path).toBe('/login')
    expect(router.currentRoute.value.query.redirect).toBe('/reports')
  })
})
