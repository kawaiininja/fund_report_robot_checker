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

async function submitLogin() {
  const wrapper = mount(LoginView)
  await wrapper.find('input[type="text"]').setValue('reviewer')
  await wrapper.find('input[type="password"]').setValue('secret')
  await wrapper.find('form').trigger('submit.prevent')
  await flushPromises()
  return wrapper
}

it('awaits router.push so a rejected navigation (lazy chunk failure) reaches the catch', async () => {
  route.query.redirect = '/audit/r1'
  login.mockResolvedValue(undefined)
  let rejectPush: (reason: unknown) => void = () => {}
  push.mockImplementation(() => new Promise((_resolve, reject) => { rejectPush = reject }))

  const wrapper = mount(LoginView)
  await wrapper.find('input[type="text"]').setValue('reviewer')
  await wrapper.find('input[type="password"]').setValue('secret')
  await wrapper.find('form').trigger('submit.prevent')
  await flushPromises()

  // 导航仍在途：loading 不得被 finally 提前复位
  expect(push).toHaveBeenCalledWith('/audit/r1')
  expect(wrapper.find('button[type="submit"]').attributes('disabled')).toBeDefined()

  rejectPush(new Error('Failed to fetch dynamically imported module'))
  await flushPromises()

  expect(wrapper.find('.login-error').exists()).toBe(true)
  expect(wrapper.find('.login-error').text()).not.toBe('')
  expect(wrapper.find('button[type="submit"]').attributes('disabled')).toBeUndefined()
})

it('does not treat a resolved NavigationFailure as a login error', async () => {
  route.query.redirect = '/audit/r1'
  login.mockResolvedValue(undefined)
  push.mockResolvedValue({ type: 4, from: '/login', to: '/audit/r1' })
  const wrapper = await submitLogin()
  expect(wrapper.find('.login-error').exists()).toBe(false)
  expect(wrapper.find('button[type="submit"]').attributes('disabled')).toBeUndefined()
})
