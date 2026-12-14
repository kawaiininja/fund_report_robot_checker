import { beforeEach, expect, it, vi } from 'vitest'
import { flushPromises, mount } from '@vue/test-utils'
import LoginView from '../LoginView.vue'

const { login, push, route } = vi.hoisted(() => ({
  login: vi.fn(), push: vi.fn(), route: { query: { redirect: '' } },
}))
vi.mock('@/stores/app', () => ({ useAppStore: () => ({ login }) }))
vi.mock('vue-router', () => ({
  useRoute: () => route,
  useRouter: () => ({ push }),
}))
beforeEach(() => {
  login.mockReset()
  push.mockReset()
})

it.each([
  ['/audit/r1?issueId=i1', '/audit/r1?issueId=i1'],
  ['//evil.com', '/dashboard'],
  ['/%5cevil.com', '/dashboard'],
  ['/a/..//evil.com', '/dashboard'],
])('redirects after real form login from %s', async (redirect, expected) => {
  route.query.redirect = redirect
  login.mockResolvedValue(undefined)
  const wrapper = mount(LoginView)
  await wrapper.find('input[type="text"]').setValue('reviewer')
  await wrapper.find('input[type="password"]').setValue('secret')
  await wrapper.find('form').trigger('submit.prevent')
  await flushPromises()
  expect(login).toHaveBeenCalledWith('reviewer', 'secret')
  expect(push).toHaveBeenCalledWith(expected)
})
