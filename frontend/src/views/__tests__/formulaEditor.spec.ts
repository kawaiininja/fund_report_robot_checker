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

  it('双击插入字段（公式未含 =）时不触发后端校验，仅提示公式未完整', async () => {
    const wrapper = mountView()
    await flushPromises()

    const select = wrapper.find('.report-select')
    await select.setValue('r1')
    await flushPromises()

    const leaf = wrapper.findAll('.key-leaf').find(l => l.text() === '资产总计')
    expect(leaf).toBeDefined()
    await leaf!.trigger('dblclick')
    await vi.advanceTimersByTimeAsync(500)
    await flushPromises()

    const textarea = wrapper.find('.formula-textarea')
    expect((textarea.element as HTMLTextAreaElement).value).toBe('[资产总计]')
    // 中间态不应触发后端校验，也不应展示错误（如 "no '=' found"）
    expect(validateFormula).not.toHaveBeenCalled()
    expect(wrapper.find('.validation-error').exists()).toBe(false)
    expect(wrapper.text()).toContain('公式尚未完整')
  })

  it('双击插入字段后，下方展示该字段实际取值', async () => {
    const wrapper = mountView()
    await flushPromises()

    const select = wrapper.find('.report-select')
    await select.setValue('r1')
    await flushPromises()

    const leaf = wrapper.findAll('.key-leaf').find(l => l.text() === '资产总计')
    await leaf!.trigger('dblclick')
    await flushPromises()

    const section = wrapper.find('.field-values')
    expect(section.exists()).toBe(true)
    expect(section.text()).toContain('资产总计')
    expect(section.text()).toContain('100')
    expect(section.text()).not.toContain('报告中未找到此字段')
    expect(section.text()).not.toContain('本期未提取到值')
  })

  it('公式引用报告中不存在的字段时显示字段提取错误', async () => {
    ;(validateFormula as any).mockResolvedValue({ valid: true, error: null, warnings: [] })
    const wrapper = mountView()
    await flushPromises()

    const select = wrapper.find('.report-select')
    await select.setValue('r1')
    await flushPromises()

    const textarea = wrapper.find('.formula-textarea')
    await textarea.setValue('[不存在的字段] = 1')
    await flushPromises()

    const section = wrapper.find('.field-values')
    expect(section.exists()).toBe(true)
    expect(section.text()).toContain('不存在的字段')
    expect(section.text()).toContain('报告中未找到此字段')
  })

  it('字段存在但取值为空时显示字段提取错误', async () => {
    ;(listUfaFields as any).mockResolvedValue([
      { category: '资产负债表', ufa_address: '应收款', label: '应收款', raw_value: '', numeric_value: null },
    ])
    const wrapper = mountView()
    await flushPromises()

    const select = wrapper.find('.report-select')
    await select.setValue('r1')
    await flushPromises()

    const leaf = wrapper.findAll('.key-leaf').find(l => l.text() === '应收款')
    await leaf!.trigger('dblclick')
    await flushPromises()

    const section = wrapper.find('.field-values')
    expect(section.exists()).toBe(true)
    expect(section.text()).toContain('应收款')
    expect(section.text()).toContain('本期未提取到值')
  })

  it('未选择报告时提示选择报告后展示字段取值，不误报错误', async () => {
    ;(validateFormula as any).mockResolvedValue({ valid: true, error: null, warnings: [] })
    const wrapper = mountView()
    await flushPromises()

    const textarea = wrapper.find('.formula-textarea')
    await textarea.setValue('[资产总计] = 1')
    await flushPromises()

    const section = wrapper.find('.field-values')
    expect(section.exists()).toBe(true)
    expect(section.text()).toContain('选择报告后展示字段取值')
    expect(section.text()).not.toContain('报告中未找到此字段')
    expect(section.text()).not.toContain('本期未提取到值')
  })

  it('快速切换报告时丢弃旧请求结果', async () => {
    ;(listReports as any).mockResolvedValue({
      items: [
        { id: 'r1', fund: { code: '000001' }, reportType: 'annual', periodEnd: '2025-12-31' },
        { id: 'r2', fund: { code: '000002' }, reportType: 'annual', periodEnd: '2025-12-31' },
      ],
      total: 2,
    })

    let resolveA: (v: any[]) => void = () => {}
    let resolveB: (v: any[]) => void = () => {}
    ;(listUfaFields as any)
      .mockReturnValueOnce(new Promise<any[]>(r => { resolveA = r }))
      .mockReturnValueOnce(new Promise<any[]>(r => { resolveB = r }))

    const wrapper = mountView()
    await flushPromises()

    const select = wrapper.find('.report-select')
    await select.setValue('r1')
    await flushPromises()

    // A 还在 pending，切换到 r2
    await select.setValue('r2')
    await flushPromises()

    // B 先返回
    resolveB([{ category: '利润表', ufa_address: '净利润', label: '净利润', raw_value: '30', numeric_value: 30 }])
    await flushPromises()

    // A 后返回（应被丢弃）
    resolveA([{ category: '资产负债表', ufa_address: '资产总计', label: '资产总计', raw_value: '100', numeric_value: 100 }])
    await flushPromises()

    // 字段树应显示 B 的字段（净利润），不是 A 的（资产总计）
    const leaves = wrapper.findAll('.key-leaf')
    const texts = leaves.map(l => l.text())
    expect(texts).toContain('净利润')
    expect(texts).not.toContain('资产总计')
  })

  it('字段列表加载失败时显示失败提示，不误报为字段不存在', async () => {
    ;(validateFormula as any).mockResolvedValue({ valid: true, error: null, warnings: [] })
    ;(listUfaFields as any).mockRejectedValue(new Error('network'))
    const wrapper = mountView()
    await flushPromises()

    const select = wrapper.find('.report-select')
    await select.setValue('r1')
    await flushPromises()

    const textarea = wrapper.find('.formula-textarea')
    await textarea.setValue('[资产总计] = 1')
    await flushPromises()

    const section = wrapper.find('.field-values')
    expect(section.exists()).toBe(true)
    expect(section.text()).toContain('字段列表加载失败')
    expect(section.text()).not.toContain('报告中未找到此字段')
  })

  it('请求在途时取消选择报告，加载态正确复位', async () => {
    let resolveA: (v: any[]) => void = () => {}
    ;(listUfaFields as any).mockReturnValueOnce(new Promise<any[]>(r => { resolveA = r }))

    const wrapper = mountView()
    await flushPromises()

    const select = wrapper.find('.report-select')
    await select.setValue('r1')
    await flushPromises()
    expect(wrapper.text()).toContain('加载字段中')

    // A 在途时取消选择（选回空项）
    await select.setValue('')
    await flushPromises()

    // A 延迟返回（应被序号守卫丢弃，且 loading 已被取消选择分支复位）
    resolveA([{ category: '资产负债表', ufa_address: '资产总计', label: '资产总计', raw_value: '100', numeric_value: 100 }])
    await flushPromises()

    expect(wrapper.text()).not.toContain('加载字段中')
    expect(wrapper.text()).toContain('请选择报告')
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
