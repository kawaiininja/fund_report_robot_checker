import { describe, it, expect, vi, beforeEach } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'
import { mount } from '@vue/test-utils'

// store 模块级 import 的全部 api 模块都需 mock（与 audit.spec.ts 同集合）
vi.mock('@/api/robot', () => ({
  sendRobotMessage: vi.fn(),
  getChatHistory: vi.fn().mockResolvedValue({ messages: [] }),
  getChatSessions: vi.fn().mockResolvedValue({ sessions: [] }),
  deleteChatSession: vi.fn(),
}))
vi.mock('@/api/report', () => ({
  getReport: vi.fn(),
  getReportContent: vi.fn(),
  getAllIssues: vi.fn(),
  triggerAudit: vi.fn(),
  getTaskProgress: vi.fn(),
}))
vi.mock('@/api/issue', () => ({
  updateIssueStatus: vi.fn(),
}))
vi.mock('@/api/analytics', () => ({
  getSummary: vi.fn(),
}))
vi.mock('@/api/memory', () => ({
  proposeFromChat: vi.fn().mockResolvedValue({ proposed: true, name: 'x.md' }),
}))

import RobotChatPanel from '@/components/RobotChatPanel.vue'
import { useAuditStore } from '@/stores/audit'
import { proposeFromChat } from '@/api/memory'

describe('RobotChatPanel – 排查上下文胶囊', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    vi.clearAllMocks()
  })

  it('未绑定问题时不显示胶囊', () => {
    const wrapper = mount(RobotChatPanel)
    expect(wrapper.find('.triage-context').exists()).toBe(false)
  })

  it('绑定问题后显示胶囊，点 ✕ 清除绑定', async () => {
    const store = useAuditStore()
    store.setRobotPanelIssueId('issue-1', '净值披露不一致')
    const wrapper = mount(RobotChatPanel)
    await wrapper.vm.$nextTick()
    const capsule = wrapper.find('.triage-context')
    expect(capsule.exists()).toBe(true)
    expect(capsule.text()).toContain('净值披露不一致')
    await wrapper.find('.triage-clear').trigger('click')
    expect(store.robotPanelIssueId).toBeNull()
    expect(wrapper.find('.triage-context').exists()).toBe(false)
  })
})

describe('RobotChatPanel – 提炼为记忆', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    localStorage.clear()
    vi.clearAllMocks()
  })

  it('点击 🧠 调用 proposeFromChat 并提示成功', async () => {
    const store = useAuditStore()
    store.robotSessionId = 'sid-1'
    const wrapper = mount(RobotChatPanel)
    await wrapper.find('.mem-propose-btn').trigger('click')
    await new Promise((r) => setTimeout(r, 10))
    expect(proposeFromChat).toHaveBeenCalledWith('sid-1')
    expect(wrapper.find('.memory-hint').text()).toContain('我的记忆')
  })

  it('409 时提示正在提炼中', async () => {
    ;(proposeFromChat as ReturnType<typeof vi.fn>).mockRejectedValueOnce({ response: { status: 409 } })
    const store = useAuditStore()
    store.robotSessionId = 'sid-1'
    const wrapper = mount(RobotChatPanel)
    await wrapper.find('.mem-propose-btn').trigger('click')
    await new Promise((r) => setTimeout(r, 10))
    expect(wrapper.find('.memory-hint').text()).toContain('正在提炼中')
  })
})
