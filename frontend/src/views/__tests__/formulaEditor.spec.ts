import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { mount, flushPromises } from '@vue/test-utils'
import { createRouter, createWebHistory } from 'vue-router'
import FormulaEditorView from '../FormulaEditorView.vue'
import { listReports } from '@/api/report'
import { validateFormula, dryRunFormula, batchValidate, listUfaFields } from '@/api/formulaEditor'

vi.mock('@/api/report', () => ({
  listReports: vi.fn(),
}))

vi.mock('@/api/formulaEditor', () => ({
  validateFormula: vi.fn(),
  dryRunFormula: vi.fn(),
  batchValidate: vi.fn(),
  listUfaFields: vi.fn(),
}))

describe('FormulaEditorView.vue', () => {
  let router: ReturnType<typeof createRouter>

  beforeEach(() => {
    vi.clearAllMocks()
    vi.useFakeTimers()

    router = createRouter({
      history: createWebHistory(),
      routes: [{ path: '/rules', name: 'Rules', component: { template: '<div>Rules</div>' } }],
    })

    ;(listReports as any).mockResolvedValue({
      items: [
        { id: 'r1', fund: { code: '000001' }, reportType: 'annual', periodEnd: '2025-12-31' },
      ],
      total: 1,
    })

    ;(listUfaFields as any).mockResolvedValue([
      { category: '资产负债表', ufa_address: '资产总计', label: '资产总计', raw_value: '100', numeric_value: 100 },
      { category: '资产负债表', ufa_address: '负债合计', label: '负债合计', raw_value: '50', numeric_value: 50 },
      { category: '利润表', ufa_address: '净利润', label: '净利润', raw_value: '30', numeric_value: 30 },
    ])
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  function mountView() {
    return mount(FormulaEditorView, {
      global: {
        plugins: [router],
        provide: {
          toast: {
            success: vi.fn(),
            error: vi.fn(),
          },
        },
      },
    })
  }

  it('选择报告后调用 listUfaFields 并渲染 key 树分组', async () => {
    const wrapper = mountView()
    await flushPromises()

    const select = wrapper.find('.report-select')
    await select.setValue('r1')
    await flushPromises()

    expect(listUfaFields).toHaveBeenCalledTimes(1)
    expect(listUfaFields).toHaveBeenCalledWith('r1')

    const categories = wrapper.findAll('.key-category-name')
    expect(categories.length).toBe(2)
    expect(categories[0].text()).toBe('资产负债表')
    expect(categories[1].text()).toBe('利润表')

    const leaves = wrapper.findAll('.key-leaf')
    expect(leaves.length).toBe(3)
    expect(leaves[0].text()).toBe('资产总计')
  })

  it('输入公式触发防抖校验，valid=false 时显示错误文本', async () => {
    ;(validateFormula as any).mockResolvedValue({
      valid: false,
      error: '缺少右操作数',
      warnings: [],
    })

    const wrapper = mountView()
    await flushPromises()

    const textarea = wrapper.find('.formula-textarea')
    await textarea.setValue('资产总计 =')

    await vi.advanceTimersByTimeAsync(500)
    await flushPromises()

    expect(validateFormula).toHaveBeenCalledTimes(1)
    expect(validateFormula).toHaveBeenCalledWith('资产总计 =')
    expect(wrapper.text()).toContain('缺少右操作数')
  })

  it('输入公式触发防抖校验，warnings 列表渲染每条 message 文本', async () => {
    ;(validateFormula as any).mockResolvedValue({
      valid: true,
      error: null,
      warnings: [
        { message: 'rule1 提示', rule_no: 'R1' },
        { message: 'rule2 提示' },
      ],
    })

    const wrapper = mountView()
    await flushPromises()

    const textarea = wrapper.find('.formula-textarea')
    await textarea.setValue('A = B')

    await vi.advanceTimersByTimeAsync(500)
    await flushPromises()

    expect(validateFormula).toHaveBeenCalledTimes(1)
    expect(validateFormula).toHaveBeenCalledWith('A = B')
    expect(wrapper.text()).toContain('rule1 提示')
    expect(wrapper.text()).toContain('rule2 提示')
    expect(wrapper.text()).not.toContain('[object Object]')
  })

  it('点击试算按钮调用 dryRunFormula 并显示 status', async () => {
    ;(dryRunFormula as any).mockResolvedValue({
      report_id: 'r1',
      run_id: 'run1',
      formula: '资产总计 = 负债合计 + 净利润',
      status: 'pass',
      left_value: 100,
      right_value: 80,
      diff_value: 20,
      missing_fields: [],
      message: '',
    })

    const wrapper = mountView()
    await flushPromises()

    const select = wrapper.find('.report-select')
    await select.setValue('r1')
    await flushPromises()

    const textarea = wrapper.find('.formula-textarea')
    await textarea.setValue('资产总计 = 负债合计 + 净利润')
    await flushPromises()

    const dryRunBtn = wrapper.findAll('button').find(b => b.text() === '试算')
    expect(dryRunBtn).toBeDefined()
    await dryRunBtn!.trigger('click')
    await flushPromises()

    expect(dryRunFormula).toHaveBeenCalledTimes(1)
    expect(dryRunFormula).toHaveBeenCalledWith('r1', '资产总计 = 负债合计 + 净利润')
    expect(wrapper.text()).toContain('通过')
  })

  it('试算失败时从 detail.message 提取并 toast 错误信息', async () => {
    const toastError = vi.fn()
    ;(dryRunFormula as any).mockRejectedValue({
      response: {
        data: {
          detail: { code: 'NO_EXTRACT_RUN', message: '该报告尚无提取运行' },
        },
      },
    })

    const wrapper = mount(FormulaEditorView, {
      global: {
        plugins: [router],
        provide: {
          toast: {
            success: vi.fn(),
            error: toastError,
          },
        },
      },
    })
    await flushPromises()

    const select = wrapper.find('.report-select')
    await select.setValue('r1')
    await flushPromises()

    const textarea = wrapper.find('.formula-textarea')
    await textarea.setValue('资产总计 = 负债合计 + 净利润')
    await flushPromises()

    const dryRunBtn = wrapper.findAll('button').find(b => b.text() === '试算')
    expect(dryRunBtn).toBeDefined()
    await dryRunBtn!.trigger('click')
    await flushPromises()

    expect(dryRunFormula).toHaveBeenCalledTimes(1)
    expect(toastError).toHaveBeenCalledWith('该报告尚无提取运行')
    expect(toastError).not.toHaveBeenCalledWith('[object Object]')
  })

  it('批量校验结果显示汇总计数', async () => {
    ;(batchValidate as any).mockResolvedValue({
      total: 2,
      invalid_count: 1,
      results: [
        { index: 0, rule_no: '', valid: true, error: null, warnings: [] },
        { index: 1, rule_no: '', valid: false, error: '语法错误', warnings: [] },
      ],
    })

    const wrapper = mountView()
    await flushPromises()

    const batchTextarea = wrapper.find('.batch-textarea')
    await batchTextarea.setValue('A = B\nC =')

    const batchBtn = wrapper.findAll('button').find(b => b.text() === '批量校验')
    expect(batchBtn).toBeDefined()
    await batchBtn!.trigger('click')
    await flushPromises()

    expect(batchValidate).toHaveBeenCalledTimes(1)
    expect(batchValidate).toHaveBeenCalledWith([
      { formula: 'A = B', sheet: '当期勾稽' },
      { formula: 'C =', sheet: '当期勾稽' },
    ])
    expect(wrapper.text()).toContain('共 2 条，1 条未通过')
  })
})
