import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount } from '@vue/test-utils'
import AdminView from '../AdminView.vue'
import { listModules } from '@/api/pageConfig'

// Mock dependencies
vi.mock('@/api/admin', () => ({
  listUsers: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  listAuditLogs: vi.fn().mockResolvedValue({ items: [], total: 0 }),
  getSystemConfig: vi.fn().mockResolvedValue({ items: [] }),
  updateSystemConfig: vi.fn().mockResolvedValue({})
}))

vi.mock('@/api/scanner', () => ({
  getScannerStatus: vi.fn().mockResolvedValue({ running: false, watchDir: null, processedCount: 0 })
}))

vi.mock('@/api/pageConfig', () => ({
  listModules: vi.fn(),
  createModule: vi.fn(),
  updateModule: vi.fn(),
  deleteModule: vi.fn()
}))

describe('AdminView.vue', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('loads page modules when switching to pageconfig tab', async () => {
    ;(listModules as any).mockResolvedValue({
      modules: [
        { id: '1', moduleKey: 'mod1', displayName: 'Module 1', isActive: true, sortOrder: 1 }
      ]
    })

    const wrapper = mount(AdminView, {
      global: {
        provide: { toast: { success: vi.fn(), error: vi.fn() } }
      }
    })

    // Switch to pageconfig tab
    const tabs = wrapper.findAll('.tab-item')
    const pageconfigTab = tabs.find(t => t.text().includes('页面配置管理'))
    expect(pageconfigTab).toBeDefined()
    
    await pageconfigTab!.trigger('click')
    await new Promise(resolve => setTimeout(resolve, 10))

    expect(listModules).toHaveBeenCalledWith({ pageKey: 'rules_engine', includeInactive: true })
    
    // Check if table renders the module
    const tableHtml = wrapper.find('.data-table').html()
    expect(tableHtml).toContain('Module 1')
    expect(tableHtml).toContain('mod1')
  })

  it('tab 栏不再包含「审核通道」与「审文技能」入口', () => {
    const wrapper = mount(AdminView, {
      global: {
        provide: { toast: { success: vi.fn(), error: vi.fn() } }
      }
    })
    const tabTexts = wrapper.findAll('.tab-item').map((t) => t.text())
    expect(tabTexts.some((t) => t.includes('审核通道'))).toBe(false)
    expect(tabTexts.some((t) => t.includes('审文技能'))).toBe(false)
  })
})
