import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import RulesView from '../RulesView.vue'
import { listModules, listStates, getDraft } from '@/api/pageConfig'
import { previewTextAuditPrompt } from '@/api/textAuditConfig'

// Mock dependencies
vi.mock('@/api/pageConfig', () => ({
  listModules: vi.fn(),
  listStates: vi.fn(),
  putState: vi.fn(),
  getDraft: vi.fn(),
  upsertDraft: vi.fn(),
  deleteDraft: vi.fn()
}))

vi.mock('@/api/rule', () => ({
  listUnifiedRules: vi.fn().mockResolvedValue({ rules: [], total: 0 }),
  getRuleCategories: vi.fn().mockResolvedValue([]),
}))

vi.mock('@/api/fundInfo', () => ({
  listFundInfoSheets: vi.fn().mockResolvedValue([]),
  listFundInfo: vi.fn().mockResolvedValue({ data: [], total: 0 }),
}))

vi.mock('@/api/extractionRules', () => ({
  listExtractionRuleSheets: vi.fn().mockResolvedValue([]),
  listExtractionRules: vi.fn().mockResolvedValue({ data: [], total: 0 }),
}))

vi.mock('@/api/reconRules', () => ({
  listReconRuleSheets: vi.fn().mockResolvedValue([]),
  listReconRules: vi.fn().mockResolvedValue({ data: [], total: 0 }),
}))

vi.mock('@/api/textAuditConfig', () => ({
  listTextAuditRules: vi.fn().mockResolvedValue({ reportType: '', items: [] }),
  createTextAuditRule: vi.fn(),
  updateTextAuditRule: vi.fn(),
  deleteTextAuditRule: vi.fn(),
  batchImportBannedWords: vi.fn(),
  listTextAuditPromptSegments: vi.fn().mockResolvedValue({ reportType: '', items: [] }),
  createTextAuditPromptSegment: vi.fn(),
  updateTextAuditPromptSegment: vi.fn(),
  deleteTextAuditPromptSegment: vi.fn(),
  listTextAuditExecParams: vi.fn().mockResolvedValue({ reportType: '', items: [] }),
  updateTextAuditExecParams: vi.fn(),
  deleteTextAuditExecParam: vi.fn(),
  previewTextAuditPrompt: vi.fn().mockResolvedValue({
    prompt: 'p', reportType: '', sectionId: 'sec1', revision: 1,
  }),
}))

describe('RulesView.vue', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    
    // Provide a default mock implementation for listModules
    ;(listModules as any).mockResolvedValue({
      pageKey: 'rules_engine',
      modules: [
        {
          moduleKey: 'classification',
          displayName: 'Mock 报告分类',
          icon: '🏷️',
          ruleKind: 'classification',
          sortOrder: 10
        },
        {
          moduleKey: 'extraction',
          displayName: 'Mock 数据提取',
          icon: '📝',
          sortOrder: 30
        }
      ]
    })

    ;(listStates as any).mockResolvedValue({
      states: [
        {
          moduleKey: '_global',
          version: 1,
          stateData: { activeTab: 'extraction' }
        },
        {
          moduleKey: 'classification',
          version: 1,
          stateData: { page: 3, filters: { search: 'test_search' } }
        }
      ]
    })
  })

  it('loads dynamic tabs from backend', async () => {
    const wrapper = mount(RulesView, {
      global: {
        provide: {
          toast: {
            success: vi.fn(),
            error: vi.fn(),
          }
        }
      }
    })

    // Wait for async onMounted to finish
    await new Promise(resolve => setTimeout(resolve, 0))

    // listModules should be called once with pageKey: 'rules_engine'
    expect(listModules).toHaveBeenCalledTimes(1)
    expect(listModules).toHaveBeenCalledWith({ pageKey: 'rules_engine' })

    // Check if tabs are rendered based on the mocked response
    // （公式编辑器为前端固定功能页，始终追加在模块列表末尾）
    const tabItems = wrapper.findAll('.tab-item')
    expect(tabItems.length).toBe(3)
    expect(tabItems[0].text()).toContain('Mock 报告分类')
    expect(tabItems[1].text()).toContain('Mock 数据提取')
    expect(tabItems[2].text()).toContain('公式编辑器')
  })

  it('falls back to default tabs if listModules fails', async () => {
    // Mock a failure
    ;(listModules as any).mockRejectedValue(new Error('Network Error'))

    const wrapper = mount(RulesView, {
      global: {
        provide: {
          toast: {
            success: vi.fn(),
            error: vi.fn(),
          }
        }
      }
    })

    await new Promise(resolve => setTimeout(resolve, 0))

    // Fallback tabs should be present
    const tabItems = wrapper.findAll('.tab-item')
    expect(tabItems.length).toBe(7) // classification, fundInfo, extraction, reconciliation, formulaEditor, accountExtraction, textAudit
    expect(tabItems[0].text()).toContain('报告分类')
    // 公式编辑器应紧邻钩稽公式右侧
    const labels = tabItems.map(t => t.text())
    const reconIdx = labels.findIndex(t => t.includes('钩稽公式'))
    expect(reconIdx).toBeGreaterThanOrEqual(0)
    expect(labels[reconIdx + 1]).toContain('公式编辑器')
  })

  it('hydrates view state from backend', async () => {
    const wrapper = mount(RulesView, {
      global: {
        provide: {
          toast: {
            success: vi.fn(),
            error: vi.fn(),
          }
        }
      }
    })

    // Wait for async onMounted and the setTimeout in finally block
    await new Promise(resolve => setTimeout(resolve, 150))

    expect(listStates).toHaveBeenCalledWith('rules_engine')

    // activeTab should be 'extraction' as per mock
    const activeTabItem = wrapper.find('.tab-item.active')
    expect(activeTabItem.text()).toContain('Mock 数据提取')
  })

  it('loads new rule draft when opening modal', async () => {
    ;(getDraft as any).mockResolvedValue({
      version: 1,
      draftData: { name: 'Draft Rule', category: 'draft-cat' }
    })
    // 报告分类 Tab 才有「新增规则」按钮
    ;(listStates as any).mockResolvedValue({
      states: [
        {
          moduleKey: '_global',
          version: 1,
          stateData: { activeTab: 'classification' },
        },
      ],
    })

    const wrapper = mount(RulesView, {
      global: {
        provide: {
          toast: { success: vi.fn(), error: vi.fn() }
        }
      }
    })

    await new Promise(resolve => setTimeout(resolve, 150))

    // Trigger open modal
    const buttons = wrapper.findAll('.btn')
    const addBtn = buttons.find(b => b.text().includes('新增'))
    expect(addBtn).toBeDefined()

    await addBtn!.trigger('click')
    await new Promise(resolve => setTimeout(resolve, 10))

    expect(getDraft).toHaveBeenCalledWith('rule_forms', { draftType: 'new_rule' })

    const nameInput = wrapper.find('.modal-body input')
    expect((nameInput.element as HTMLInputElement).value).toBe('Draft Rule')
  })

  it('loads prompt preview on direct textAudit entry with prompts sub-panel restored', async () => {
    // 视图状态恢复：activeTab=textAudit 且 activeSubPanel=prompts
    ;(listStates as any).mockResolvedValue({
      states: [
        { moduleKey: '_global', version: 1, stateData: { activeTab: 'textAudit' } },
        { moduleKey: 'textAudit', version: 1, stateData: { reportType: '', activeSubPanel: 'prompts' } },
      ],
    })

    const wrapper = mount(RulesView, {
      global: {
        provide: {
          toast: { success: vi.fn(), error: vi.fn() }
        }
      }
    })
    expect(wrapper.exists()).toBe(true)

    // 预览请求带 500ms debounce
    await new Promise(resolve => setTimeout(resolve, 700))

    expect(previewTextAuditPrompt).toHaveBeenCalled()
  })
})
