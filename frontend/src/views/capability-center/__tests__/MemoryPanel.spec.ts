import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import MemoryPanel from '../MemoryPanel.vue'
import { listMemories, getMemory, confirmMemory, archiveMemory } from '@/api/memory'

vi.mock('@/api/memory', () => ({
  listMemories: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  getMemory: vi.fn(),
  createMemory: vi.fn(),
  updateMemory: vi.fn(),
  confirmMemory: vi.fn().mockResolvedValue({}),
  archiveMemory: vi.fn().mockResolvedValue({}),
  deleteMemory: vi.fn(),
  proposeFromChat: vi.fn(),
}))

const ITEM = {
  name: '2026-08-04-口径.md',
  title: '季报净值披露口径必须一致',
  tags: ['净值'],
  scopes: ['chat', 'text_audit'],
  source: { type: 'issue_resolution', ref: 'r1/i1' },
  created_at: '2026-08-04T10:23:00+08:00',
  confirmed_by: '',
  updated_at: '2026-08-04 10:23',
}

const mountPanel = (canEdit = true) =>
  mount(MemoryPanel, {
    props: { canEdit },
    global: { provide: { toast: { success: vi.fn(), error: vi.fn() } } },
  })

describe('MemoryPanel', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    ;(listMemories as ReturnType<typeof vi.fn>).mockResolvedValue({ items: [ITEM], total: 1 })
  })

  it('默认加载待确认列表', async () => {
    const wrapper = mountPanel()
    await new Promise((r) => setTimeout(r, 10))
    expect(listMemories).toHaveBeenCalledWith('pending')
    expect(wrapper.text()).toContain('季报净值披露口径必须一致')
    expect(wrapper.text()).toContain('问题处理')
  })

  it('切换状态 chip 重新加载', async () => {
    const wrapper = mountPanel()
    await new Promise((r) => setTimeout(r, 10))
    const confirmedChip = wrapper.findAll('.mem-chip').find((c) => c.text().includes('已生效'))
    await confirmedChip!.trigger('click')
    expect(listMemories).toHaveBeenCalledWith('confirmed')
  })

  it('只读角色隐藏确认/废弃按钮', async () => {
    ;(getMemory as ReturnType<typeof vi.fn>).mockResolvedValue({ ...ITEM, content: '正文内容', state: 'pending' })
    const wrapper = mountPanel(false)
    await new Promise((r) => setTimeout(r, 10))
    await wrapper.find('.mem-item').trigger('click')  // 操作按钮在展开的详情区内
    await new Promise((r) => setTimeout(r, 10))
    expect(wrapper.find('.mem-confirm').exists()).toBe(false)
    expect(wrapper.find('.mem-archive').exists()).toBe(false)
  })

  it('确认后刷新列表并 toast', async () => {
    ;(getMemory as ReturnType<typeof vi.fn>).mockResolvedValue({ ...ITEM, content: '正文内容', state: 'pending' })
    const toast = { success: vi.fn(), error: vi.fn() }
    const wrapper = mount(MemoryPanel, { props: { canEdit: true }, global: { provide: { toast } } })
    await new Promise((r) => setTimeout(r, 10))
    await wrapper.find('.mem-item').trigger('click')  // 展开详情，露出操作按钮
    await new Promise((r) => setTimeout(r, 10))
    await wrapper.find('.mem-confirm').trigger('click')
    await new Promise((r) => setTimeout(r, 10))
    expect(confirmMemory).toHaveBeenCalledWith(ITEM.name)
    expect(toast.success).toHaveBeenCalled()
  })

  it('点击条目展开详情', async () => {
    ;(getMemory as ReturnType<typeof vi.fn>).mockResolvedValue({ ...ITEM, content: '正文内容', state: 'pending' })
    const wrapper = mountPanel()
    await new Promise((r) => setTimeout(r, 10))
    await wrapper.find('.mem-item').trigger('click')
    await new Promise((r) => setTimeout(r, 10))
    expect(getMemory).toHaveBeenCalledWith(ITEM.name)
    expect(wrapper.text()).toContain('正文内容')
  })

  it('归档按钮文字按状态区分：待确认显示「废弃」，已生效显示「归档」', async () => {
    ;(getMemory as ReturnType<typeof vi.fn>).mockResolvedValue({ ...ITEM, content: '正文内容', state: 'pending' })
    const wrapper = mountPanel()
    await new Promise((r) => setTimeout(r, 10))
    await wrapper.find('.mem-item').trigger('click')
    await new Promise((r) => setTimeout(r, 10))
    expect(wrapper.find('.mem-archive').text()).toContain('废弃')
    expect(wrapper.find('.mem-archive').text()).not.toContain('归档')

    const confirmedChip = wrapper.findAll('.mem-chip').find((c) => c.text().includes('已生效'))
    ;(getMemory as ReturnType<typeof vi.fn>).mockResolvedValue({ ...ITEM, content: '正文内容', state: 'confirmed' })
    await confirmedChip!.trigger('click')
    await new Promise((r) => setTimeout(r, 10))
    await wrapper.find('.mem-item').trigger('click')
    await new Promise((r) => setTimeout(r, 10))
    expect(wrapper.find('.mem-archive').text()).toContain('归档')
    expect(wrapper.find('.mem-archive').text()).not.toContain('废弃')
  })
})
