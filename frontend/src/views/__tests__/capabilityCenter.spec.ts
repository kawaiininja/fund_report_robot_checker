import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, VueWrapper } from '@vue/test-utils'
import CapabilityCenterView from '../CapabilityCenterView.vue'
import { getSystemConfig, updateSystemConfig } from '@/api/admin'

vi.mock('@/api/admin', () => ({
  getSystemConfig: vi.fn().mockResolvedValue({ items: [] }),
  updateSystemConfig: vi.fn().mockResolvedValue({})
}))

vi.mock('@/api/channelL', () => ({
  listSkills: vi.fn().mockResolvedValue({ total: 0, items: [] }),
  listVersions: vi.fn().mockResolvedValue([]),
  importSkillMarkdown: vi.fn(),
  exportSkill: vi.fn(),
  listRuns: vi.fn().mockResolvedValue([])
}))

const mountChannelsTab = async (
  configItems: { key: string; value: string }[]
): Promise<VueWrapper> => {
  ;(getSystemConfig as ReturnType<typeof vi.fn>).mockResolvedValue({ items: configItems })
  const wrapper = mount(CapabilityCenterView, {
    global: {
      provide: { toast: { success: vi.fn(), error: vi.fn() } }
    }
  })

  const channelsTab = wrapper.findAll('.tab-item').find((t) => t.text().includes('审核通道'))
  expect(channelsTab).toBeDefined()
  await channelsTab!.trigger('click')
  await new Promise((resolve) => setTimeout(resolve, 10))
  return wrapper
}

const isChannelChecked = (wrapper: VueWrapper, labelText: string): boolean => {
  const label = wrapper.findAll('label').find((l) => l.text().includes(labelText))
  expect(label, `找不到包含「${labelText}」的 label`).toBeDefined()
  return (label!.find('input[type="checkbox"]').element as HTMLInputElement).checked
}

describe('能力中心：tab 结构', () => {
  it('包含「审核通道」与「审文技能」两个 tab', async () => {
    const wrapper = mount(CapabilityCenterView, {
      global: {
        provide: { toast: { success: vi.fn(), error: vi.fn() } }
      }
    })
    const tabTexts = wrapper.findAll('.tab-item').map((t) => t.text())
    expect(tabTexts.some((t) => t.includes('审核通道'))).toBe(true)
    expect(tabTexts.some((t) => t.includes('审文技能'))).toBe(true)
    expect(tabTexts).toHaveLength(2)
  })
})

describe('能力中心 审核通道：L fail-closed / U·B·C fail-open', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('key 缺失：L 未勾选，U/B/C 勾选', async () => {
    const wrapper = await mountChannelsTab([])
    expect(isChannelChecked(wrapper, '通道 L')).toBe(false)
    expect(isChannelChecked(wrapper, '通道 U')).toBe(true)
    expect(isChannelChecked(wrapper, '通道 B')).toBe(true)
    expect(isChannelChecked(wrapper, '通道 C')).toBe(true)
  })

  it('L 值为 "false"：未勾选', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_l_enabled', value: 'false' }
    ])
    expect(isChannelChecked(wrapper, '通道 L')).toBe(false)
  })

  it('L 值为垃圾值（"1"）：未勾选', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_l_enabled', value: '1' }
    ])
    expect(isChannelChecked(wrapper, '通道 L')).toBe(false)
  })

  it('L 值仅为 "true"：勾选', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_l_enabled', value: 'true' }
    ])
    expect(isChannelChecked(wrapper, '通道 L')).toBe(true)
  })

  it('L 值为 "  True  "（去空白 + 大小写不敏感）：勾选', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_l_enabled', value: '  True  ' }
    ])
    expect(isChannelChecked(wrapper, '通道 L')).toBe(true)
  })

  it('U/B/C 仅明确 "false" 时未勾选，其他值保持勾选', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_u_enabled', value: 'false' },
      { key: 'audit_channel_b_enabled', value: '0' },
      { key: 'audit_channel_c_enabled', value: 'garbage' }
    ])
    expect(isChannelChecked(wrapper, '通道 U')).toBe(false)
    expect(isChannelChecked(wrapper, '通道 B')).toBe(true)
    expect(isChannelChecked(wrapper, '通道 C')).toBe(true)
  })

  it('L 复选框文案标注默认关闭', async () => {
    const wrapper = await mountChannelsTab([])
    const label = wrapper.findAll('label').find((l) => l.text().includes('通道 L'))
    expect(label!.text()).toContain('默认关闭')
  })
})

describe('能力中心 审核通道：L 按需触发子开关（audit_channel_l_ondemand_enabled）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('key 缺失：勾选（缺省开启）', async () => {
    const wrapper = await mountChannelsTab([])
    expect(isChannelChecked(wrapper, '允许审文机器人按需触发通道 L')).toBe(true)
  })

  it('值为 "false"：未勾选', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_l_ondemand_enabled', value: 'false' }
    ])
    expect(isChannelChecked(wrapper, '允许审文机器人按需触发通道 L')).toBe(false)
  })

  it('值为 "true"：勾选', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_l_ondemand_enabled', value: 'true' }
    ])
    expect(isChannelChecked(wrapper, '允许审文机器人按需触发通道 L')).toBe(true)
  })

  it('取消勾选并保存：经 system_config 写入 "false" 字符串', async () => {
    const wrapper = await mountChannelsTab([])
    const label = wrapper
      .findAll('label')
      .find((l) => l.text().includes('允许审文机器人按需触发通道 L'))
    await label!.find('input[type="checkbox"]').setValue(false)

    const saveBtn = wrapper.findAll('button').find((b) => b.text().includes('保存'))
    expect(saveBtn).toBeDefined()
    await saveBtn!.trigger('click')
    await new Promise((resolve) => setTimeout(resolve, 10))

    expect(updateSystemConfig).toHaveBeenCalledWith(
      expect.arrayContaining([
        expect.objectContaining({ key: 'audit_channel_l_ondemand_enabled', value: 'false' }),
      ]),
    )
  })

  it('勾选并保存：经 system_config 写入 "true" 字符串', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_l_ondemand_enabled', value: 'false' }
    ])
    const label = wrapper
      .findAll('label')
      .find((l) => l.text().includes('允许审文机器人按需触发通道 L'))
    await label!.find('input[type="checkbox"]').setValue(true)

    const saveBtn = wrapper.findAll('button').find((b) => b.text().includes('保存'))
    await saveBtn!.trigger('click')
    await new Promise((resolve) => setTimeout(resolve, 10))

    expect(updateSystemConfig).toHaveBeenCalledWith(
      expect.arrayContaining([
        expect.objectContaining({ key: 'audit_channel_l_ondemand_enabled', value: 'true' }),
      ]),
    )
  })
})

describe('能力中心：导航与路由接入', () => {
  beforeEach(async () => {
    const { createPinia, setActivePinia } = await import('pinia')
    setActivePinia(createPinia())
  })

  it('navItems 中能力中心位于规则引擎与知识库管理之间', async () => {
    const { useAppStore } = await import('@/stores/app')
    const names = useAppStore().navItems.map((n) => n.name)
    const idxRules = names.indexOf('Rules')
    const idxCapability = names.indexOf('CapabilityCenter')
    const idxKb = names.indexOf('KnowledgeBase')
    expect(idxCapability).toBeGreaterThan(-1)
    expect(idxRules).toBeLessThan(idxCapability)
    expect(idxCapability).toBeLessThan(idxKb)
    const item = useAppStore().navItems[idxCapability]
    expect(item).toMatchObject({ path: '/capabilities', title: '能力中心', icon: '🧩' })
  })

  it('路由 /capabilities 存在且要求 admin 角色', async () => {
    const { default: router } = await import('@/router/index')
    const record = router.getRoutes().find((r) => r.name === 'CapabilityCenter')
    expect(record).toBeDefined()
    expect(record!.path).toBe('/capabilities')
    expect(record!.meta.requiredRole).toBe('admin')
    expect(record!.meta.title).toBe('能力中心')
  })
})
