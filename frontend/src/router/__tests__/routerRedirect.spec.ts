import { beforeEach, describe, expect, it, vi } from 'vitest'

vi.mock('@/views/LoginView.vue', () => ({ default: { template: '<div />' } }))
vi.mock('@/views/DashboardView.vue', () => ({ default: { template: '<div />' } }))
vi.mock('@/views/AuditWorkbenchView.vue', () => ({ default: { template: '<div />' } }))
vi.mock('@/views/ReportsView.vue', () => ({ default: { template: '<div />' } }))

import router from '../index'

function jwtWithExp(expSeconds: number): string {
  const header = btoa(JSON.stringify({ alg: 'HS256', typ: 'JWT' }))
  const payload = btoa(JSON.stringify({ sub: 'reviewer', exp: expSeconds }))
  return `${header}.${payload}.signature`
}

const futureExp = () => Math.floor(Date.now() / 1000) + 3600
const pastExp = () => Math.floor(Date.now() / 1000) - 3600

beforeEach(async () => {
  localStorage.clear()
  await router.push('/login')
})

describe('路由守卫：已登录访问 /login 回跳', () => {
  it.each([
    ['/audit/r1?issueId=i1', '/audit/r1?issueId=i1'],
    ['//evil.com', '/dashboard'],
    ['/%5cevil.com', '/dashboard'],
    ['/a/..//evil.com', '/dashboard'],
    ['/login?redirect=/audit/r1', '/dashboard'],
  ])('有效 token 时 redirect=%s 经 sanitizeInternalRedirect 落到 %s', async (redirect, expected) => {
    localStorage.setItem('access_token', jwtWithExp(futureExp()))
    await router.push({ path: '/login', query: { redirect } })
    expect(router.currentRoute.value.fullPath).toBe(expected)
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
