import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, VueWrapper } from '@vue/test-utils'
import CapabilityCenterView from '../CapabilityCenterView.vue'
import { getSystemConfig, updateSystemConfig } from '@/api/admin'
import { listTextAuditRules, previewTextAuditPrompt } from '@/api/textAuditConfig'
import { listMemories } from '@/api/memory'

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

vi.mock('@/api/textAuditConfig', () => ({
  listTextAuditRules: vi.fn().mockResolvedValue({ items: [] }),
  createTextAuditRule: vi.fn().mockResolvedValue({}),
  updateTextAuditRule: vi.fn().mockResolvedValue({}),
  deleteTextAuditRule: vi.fn().mockResolvedValue({}),
  batchImportBannedWords: vi.fn().mockResolvedValue({ created: [], skipped: [] }),
  listTextAuditPromptSegments: vi.fn().mockResolvedValue({ items: [] }),
  createTextAuditPromptSegment: vi.fn().mockResolvedValue({}),
  updateTextAuditPromptSegment: vi.fn().mockResolvedValue({}),
  deleteTextAuditPromptSegment: vi.fn().mockResolvedValue({}),
  listTextAuditExecParams: vi.fn().mockResolvedValue({ items: [] }),
  updateTextAuditExecParams: vi.fn().mockResolvedValue({}),
  deleteTextAuditExecParam: vi.fn().mockResolvedValue({}),
  previewTextAuditPrompt: vi.fn().mockResolvedValue({ revision: 'test-rev', prompt: 'prompt-body' })
}))

vi.mock('@/api/pageConfig', () => ({
  listModules: vi.fn().mockResolvedValue({ pageKey: 'capability_center', modules: [] }),
  listStates: vi.fn().mockResolvedValue({ states: [] }),
  patchState: vi.fn().mockResolvedValue({ version: 1 }),
  getState: vi.fn().mockResolvedValue(null),
  getDraft: vi.fn().mockResolvedValue(null),
  upsertDraft: vi.fn().mockResolvedValue({ version: 1 }),
  deleteDraft: vi.fn().mockResolvedValue({}),
  extractConflictError: vi.fn().mockReturnValue(null)
}))

vi.mock('@/api/memory', () => ({
  listMemories: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  getMemory: vi.fn(),
  createMemory: vi.fn(),
  updateMemory: vi.fn(),
  confirmMemory: vi.fn(),
  archiveMemory: vi.fn(),
  deleteMemory: vi.fn(),
  proposeFromChat: vi.fn(),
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

  const channelsTab = wrapper.findAll('.tab-item').find((t) => t.text().includes('我的能力圈'))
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
  it('包含「我的能力圈」「文字审核」「审文SKILLS」「我的记忆」四个 tab', async () => {
    const wrapper = mount(CapabilityCenterView, {
      global: {
        provide: { toast: { success: vi.fn(), error: vi.fn() } }
      }
    })
    const tabTexts = wrapper.findAll('.tab-item').map((t) => t.text())
    expect(tabTexts.some((t) => t.includes('我的能力圈'))).toBe(true)
    expect(tabTexts.some((t) => t.includes('文字审核'))).toBe(true)
    expect(tabTexts.some((t) => t.includes('审文SKILLS'))).toBe(true)
    expect(tabTexts.some((t) => t.includes('我的记忆'))).toBe(true)
    expect(tabTexts).toHaveLength(4)
    // 文字审核位于我的能力圈与审文SKILLS之间；我的记忆在最后
    const idxChannels = tabTexts.findIndex((t) => t.includes('我的能力圈'))
    const idxTextAudit = tabTexts.findIndex((t) => t.includes('文字审核'))
    const idxSkills = tabTexts.findIndex((t) => t.includes('审文SKILLS'))
    const idxMemory = tabTexts.findIndex((t) => t.includes('我的记忆'))
    expect(idxChannels).toBeLessThan(idxTextAudit)
    expect(idxTextAudit).toBeLessThan(idxSkills)
    expect(idxSkills).toBeLessThan(idxMemory)
  })

  it('「我的记忆」tab 渲染 MemoryPanel 并显示待确认角标', async () => {
    ;(listMemories as ReturnType<typeof vi.fn>).mockResolvedValue({ items: [], total: 3 })
    const wrapper = mount(CapabilityCenterView, {
      global: { provide: { toast: { success: vi.fn(), error: vi.fn() } } },
    })
    await new Promise((r) => setTimeout(r, 10))
    const tab = wrapper.findAll('.tab-item').find((t) => t.text().includes('我的记忆'))
    expect(tab).toBeDefined()
    expect(tab!.text()).toContain('(3)')
    await tab!.trigger('click')
    await new Promise((r) => setTimeout(r, 10))
    expect(wrapper.find('.memory-panel').exists()).toBe(true)
  })
})

describe('能力中心 我的能力圈：L fail-closed / U·B·C fail-open', () => {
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

describe('能力中心 我的能力圈：L 按需触发子开关（audit_channel_l_ondemand_enabled）', () => {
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

  it('按需 L 开关旁展示 channel-l-worker 启动提示', async () => {
    const wrapper = await mountChannelsTab([])
    const text = wrapper.text()
    expect(text).toContain('channel-l-worker')
    expect(text).toContain('python -m app.workers.channel_l_worker')
    expect(text).toContain('AGENTS.md')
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

describe('能力中心 文字审核：配置加载与预览', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  const mountTextAuditTab = async (): Promise<VueWrapper> => {
    const wrapper = mount(CapabilityCenterView, {
      global: {
        provide: { toast: { success: vi.fn(), error: vi.fn() } }
      }
    })
    // 等待 onMounted 完成且视图状态 hydration 关闭（100ms 定时器）
    await new Promise((resolve) => setTimeout(resolve, 150))
    const textAuditTab = wrapper.findAll('.tab-item').find((t) => t.text().includes('文字审核'))
    expect(textAuditTab).toBeDefined()
    await textAuditTab!.trigger('click')
    await new Promise((resolve) => setTimeout(resolve, 10))
    return wrapper
  }

  it('切到文字审核 tab：加载配置（测试环境无 pinia 时为只读模式）', async () => {
    const wrapper = await mountTextAuditTab()
    expect(listTextAuditRules).toHaveBeenCalledWith('')
    expect(wrapper.text()).toContain('文字审核配置（通道 C）')
    expect(wrapper.text()).toContain('只读模式')
  })

  it('切到提示词子面板时加载 prompt 预览', async () => {
    const wrapper = await mountTextAuditTab()
    const promptsChip = wrapper.findAll('.sub-cat-chip').find((c) => c.text().includes('提示词与参数'))
    expect(promptsChip).toBeDefined()
    await promptsChip!.trigger('click')
    // 预览加载有 500ms 防抖
    await new Promise((resolve) => setTimeout(resolve, 700))
    expect(previewTextAuditPrompt).toHaveBeenCalledWith('', 'sec1')
    expect(wrapper.find('.text-audit-preview-text').exists()).toBe(true)
    expect(wrapper.find('.text-audit-preview-text').text()).toBe('prompt-body')
  })
})
