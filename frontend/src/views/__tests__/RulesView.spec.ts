import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import RulesView from '../RulesView.vue'
import { listModules, listStates, getDraft } from '@/api/pageConfig'

const mockRoute = vi.hoisted(() => ({ query: {} as Record<string, any> }))

// Mock dependencies
vi.mock('vue-router', () => ({
  useRoute: () => mockRoute,
}))

vi.mock('@/api/pageConfig', () => ({
  listModules: vi.fn(),
  listStates: vi.fn(),
  putState: vi.fn(),
  getDraft: vi.fn(),
  upsertDraft: vi.fn(),
  deleteDraft: vi.fn(),
  extractConflictError: vi.fn().mockReturnValue(null)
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
  listExtractionRuleSheets: vi.fn().mockResolvedValue({ sheets: [], filename: '' }),
  listExtractionRules: vi.fn().mockResolvedValue({ sheet: '', headers: [], items: [], total: 0 }),
  addExtractionRuleRow: vi.fn(),
  updateExtractionRuleRow: vi.fn(),
  deleteExtractionRuleRow: vi.fn(),
  exportExtractionRuleSheet: vi.fn(),
  importExtractionRuleRows: vi.fn(),
}))

vi.mock('@/api/reconRules', () => ({
  listReconRuleSheets: vi.fn().mockResolvedValue([]),
  listReconRules: vi.fn().mockResolvedValue({ data: [], total: 0 }),
}))

vi.mock('@/api/accountExtractionRules', () => ({
  listAccountRuleSheets: vi.fn().mockResolvedValue({ sheets: [], filename: '' }),
  listAccountRules: vi.fn().mockResolvedValue({ sheet: '', headers: [], items: [], total: 0 }),
  addAccountRuleRow: vi.fn(),
  updateAccountRuleRow: vi.fn(),
  deleteAccountRuleRow: vi.fn(),
  exportAccountRuleSheet: vi.fn(),
  importAccountRuleRows: vi.fn(),
}))

describe('RulesView.vue', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    mockRoute.query = {}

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
    expect(tabItems.length).toBe(5) // classification, fundInfo, extraction, reconciliation, formulaEditor（textAudit 迁至能力中心，accountExtraction 并入数据提取）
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

  it('normalizes legacy _global.activeTab accountExtraction to extraction', async () => {
    ;(listStates as any).mockResolvedValue({
      states: [
        { moduleKey: '_global', version: 1, stateData: { activeTab: 'accountExtraction' } },
      ],
    })

    const wrapper = mount(RulesView, {
      global: { provide: { toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } } }
    })
    await new Promise(resolve => setTimeout(resolve, 150))

    const activeTabItem = wrapper.find('.tab-item.active')
    expect(activeTabItem.text()).toContain('Mock 数据提取')
  })

  it('renders account-extraction chip inside extraction tab after 3.1 sheets', async () => {
    const { listExtractionRuleSheets } = await import('@/api/extractionRules')
    ;(listExtractionRuleSheets as any).mockResolvedValue({
      sheets: [
        { name: '表格要素提取规则', rows: 10 },
        { name: '表格命名规则（关键词）', rows: 8 },
        { name: '3.1 主要会计数据和财务指标提取规则', rows: 6 },
      ],
      filename: '表格提取规则表.xlsx'
    })
    const { listAccountRuleSheets } = await import('@/api/accountExtractionRules')
    ;(listAccountRuleSheets as any).mockResolvedValue({
      sheets: [{ name: '账务数据提取规则', rows: 12 }],
      filename: '账务数据提取规则表.xlsx'
    })
    ;(listStates as any).mockResolvedValue({
      states: [{ moduleKey: '_global', version: 1, stateData: { activeTab: 'extraction' } }],
    })

    const wrapper = mount(RulesView, {
      global: { provide: { toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } } }
    })
    await new Promise(resolve => setTimeout(resolve, 150))

    const chips = wrapper.findAll('.sub-cat-chip').map(c => c.text())
    expect(chips.some(t => t.includes('3.1 主要会计数据和财务指标提取规则'))).toBe(true)
    const acctIdx = chips.findIndex(t => t.includes('账务数据提取规则'))
    expect(acctIdx).toBeGreaterThan(-1)
    // 账务 chip 位于 3.1 之后（追加在 chip 行末尾）
    expect(acctIdx).toBe(chips.length - 1)
  })

  it('maps legacy ?tab=accountExtraction deep link to extraction tab with acct chip selected', async () => {
    const { listAccountRuleSheets, listAccountRules } = await import('@/api/accountExtractionRules')
    ;(listAccountRuleSheets as any).mockResolvedValue({
      sheets: [{ name: '账务数据提取规则', rows: 12 }],
      filename: '账务数据提取规则表.xlsx'
    })
    ;(listAccountRules as any).mockResolvedValue({ sheet: '账务数据提取规则', headers: [], items: [], total: 0 })
    // 覆盖 beforeEach 默认的 _global activeTab，让 activeTab 保持初始默认值 classification
    // 只有深链映射分支真正执行时，断言才能通过
    ;(listStates as any).mockResolvedValue({ states: [] })
    mockRoute.query = { tab: 'accountExtraction' }

    const wrapper = mount(RulesView, {
      global: { provide: { toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } } }
    })
    await new Promise(resolve => setTimeout(resolve, 150))

    expect(wrapper.find('.tab-item.active').text()).toContain('Mock 数据提取')
    const acctChip = wrapper.findAll('.sub-cat-chip').find(c => c.text().includes('账务数据提取规则'))
    expect(acctChip).toBeDefined()
    expect(acctChip!.classes()).toContain('active')
  })

  it('calls account-extraction export API when acct chip is active', async () => {
    const acctApi = await import('@/api/accountExtractionRules')
    ;(acctApi.listAccountRuleSheets as any).mockResolvedValue({
      sheets: [{ name: '账务数据提取规则', rows: 12 }],
      filename: '账务数据提取规则表.xlsx'
    })
    ;(acctApi.listAccountRules as any).mockResolvedValue({ sheet: '账务数据提取规则', headers: [], items: [], total: 0 })
    ;(listStates as any).mockResolvedValue({
      states: [
        { moduleKey: '_global', version: 1, stateData: { activeTab: 'extraction' } },
        { moduleKey: 'extraction', version: 1, stateData: { acctActiveSheet: '账务数据提取规则' } },
      ],
    })

    const wrapper = mount(RulesView, {
      global: { provide: { toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } } }
    })
    await new Promise(resolve => setTimeout(resolve, 150))

    const exportBtn = wrapper.findAll('.btn').find(b => b.text().includes('导出'))
    expect(exportBtn).toBeDefined()
    await exportBtn!.trigger('click')
    expect(acctApi.exportAccountRuleSheet).toHaveBeenCalledWith('账务数据提取规则')
  })

  it('switches from acct chip to ext sheet chip on click', async () => {
    const extApi = await import('@/api/extractionRules')
    ;(extApi.listExtractionRuleSheets as any).mockResolvedValue({
      sheets: [{ name: '表格要素提取规则', rows: 10 }],
      filename: '表格提取规则表.xlsx'
    })
    ;(extApi.listExtractionRules as any).mockResolvedValue({
      sheet: '表格要素提取规则', headers: ['表格名称'], items: [{ 表格名称: '资产负债表' }], total: 1
    })
    const acctApi = await import('@/api/accountExtractionRules')
    ;(acctApi.listAccountRuleSheets as any).mockResolvedValue({
      sheets: [{ name: '账务数据提取规则', rows: 12 }],
      filename: '账务数据提取规则表.xlsx'
    })
    ;(acctApi.listAccountRules as any).mockResolvedValue({ sheet: '账务数据提取规则', headers: [], items: [], total: 0 })
    ;(listStates as any).mockResolvedValue({
      states: [
        { moduleKey: '_global', version: 1, stateData: { activeTab: 'extraction' } },
        { moduleKey: 'extraction', version: 1, stateData: { acctActiveSheet: '账务数据提取规则' } },
      ],
    })

    const wrapper = mount(RulesView, {
      global: { provide: { toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } } }
    })
    await new Promise(resolve => setTimeout(resolve, 150))

    // 初始：账务 chip 激活
    const acctChipBefore = wrapper.findAll('.sub-cat-chip').find(c => c.text().includes('账务数据提取规则'))
    expect(acctChipBefore!.classes()).toContain('active')

    // 点击 ext chip：应切回表格提取管线
    const extChip = wrapper.findAll('.sub-cat-chip').find(c => c.text().includes('表格要素提取规则'))
    await extChip!.trigger('click')
    await new Promise(resolve => setTimeout(resolve, 50))

    expect(extApi.listExtractionRules).toHaveBeenCalledWith(expect.objectContaining({ sheet: '表格要素提取规则' }))
    const extChipAfter = wrapper.findAll('.sub-cat-chip').find(c => c.text().includes('表格要素提取规则'))
    const acctChipAfter = wrapper.findAll('.sub-cat-chip').find(c => c.text().includes('账务数据提取规则'))
    expect(extChipAfter!.classes()).toContain('active')
    expect(acctChipAfter!.classes()).not.toContain('active')
  })

  it('keeps ext chips usable and warns non-blockingly when acct sheets fail to load', async () => {
    const { listExtractionRuleSheets } = await import('@/api/extractionRules')
    ;(listExtractionRuleSheets as any).mockResolvedValue({
      sheets: [{ name: '表格要素提取规则', rows: 10 }],
      filename: '表格提取规则表.xlsx'
    })
    const { listAccountRuleSheets } = await import('@/api/accountExtractionRules')
    ;(listAccountRuleSheets as any).mockRejectedValue(new Error('xlsx missing'))
    const toast = { success: vi.fn(), error: vi.fn(), warning: vi.fn() }
    ;(listStates as any).mockResolvedValue({
      states: [{ moduleKey: '_global', version: 1, stateData: { activeTab: 'extraction' } }],
    })

    const wrapper = mount(RulesView, { global: { provide: { toast } } })
    await new Promise(resolve => setTimeout(resolve, 150))

    const chips = wrapper.findAll('.sub-cat-chip').map(c => c.text())
    expect(chips.some(t => t.includes('表格要素提取规则'))).toBe(true)
    expect(chips.some(t => t.includes('账务数据提取规则'))).toBe(false)
    expect(toast.warning).toHaveBeenCalled()
  })
})
