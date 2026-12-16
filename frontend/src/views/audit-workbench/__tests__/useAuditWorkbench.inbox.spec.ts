import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { defineComponent, h, nextTick, reactive } from 'vue'
import { mount, config, enableAutoUnmount } from '@vue/test-utils'

const toast = { warning: vi.fn() }

config.global.stubs = {
  SubmitReviewModal: true,
  VersionHistoryModal: true,
}
config.global.provide = { ...(config.global.provide ?? {}), toast }
enableAutoUnmount(afterEach)

// Vitest does not provide localStorage by default; polyfill the minimal surface we need
const store: Record<string, string> = {}
Object.defineProperty(globalThis, 'localStorage', {
  value: {
    getItem: (key: string) => store[key] ?? null,
    setItem: (key: string, value: string) => { store[key] = value },
    removeItem: (key: string) => { delete store[key] },
    clear: () => { Object.keys(store).forEach((k) => { delete store[k] }) },
  },
  writable: true,
})

const pushSpy = vi.fn()
const routeQuery = reactive<Record<string, string>>({})
const routeParams = reactive<Record<string, string>>({})
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushSpy }),
  useRoute: () => ({ query: routeQuery, params: routeParams }),
}))

vi.mock('@/api/report', () => ({
  submitReview: vi.fn().mockResolvedValue({}),
  getCurrentAuditingReport: vi.fn(),
  downloadReport: vi.fn(),
  getReconciliationMatrix: vi.fn().mockResolvedValue([]),
  getCrossPeriod: vi.fn().mockResolvedValue({ previous_report_id: null, rows: [] }),
  getUfaSummary: vi.fn().mockResolvedValue({ available: false }),
  getUfaFields: vi.fn().mockResolvedValue({ report_id: 'r1', run_id: null, fields: [] }),
  getUfaReconciliations: vi.fn().mockResolvedValue({ report_id: 'r1', run_id: null, scope: 'current', results: [] }),
}))

const mockHandleIssue = vi.fn().mockResolvedValue(undefined)
const mockLoadReport = vi.fn().mockResolvedValue(undefined)
const mockLoadContent = vi.fn().mockResolvedValue(undefined)
const mockLoadIssues = vi.fn().mockResolvedValue(undefined)
const mockSetWorkbenchReportId = vi.fn()

const auditStore = {
  report: { id: 'r1', auditVerdict: null },
  issues: [] as any[],
  documentTree: [],
  contentHtml: '',
  loading: false,
  error: null,
  issuesError: null as string | null,
  auditRunning: false,
  auditRunningByReport: {},
  auditProgress: 0,
  auditProgressByReport: {} as Record<string, number>,
  selectedSectionId: null,
  selectedIssueId: null,
  issuesTotal: 0,
  handleIssue: mockHandleIssue,
  loadReport: mockLoadReport,
  loadContent: mockLoadContent,
  loadIssues: mockLoadIssues,
  setWorkbenchReportId: mockSetWorkbenchReportId,
  setRobotPanelIssueStats: vi.fn(),
  selectIssue: vi.fn(),
}

vi.mock('@/stores/audit', () => ({
  useAuditStore: () => auditStore,
}))

vi.mock('@/stores/app', () => ({
  useAppStore: () => ({
    toggleRobotChat: vi.fn(),
  }),
}))

vi.mock('../highlight', () => ({
  flashIssueTarget: vi.fn(),
  focusIssueHighlight: vi.fn(() => ({ ok: true, containerFocused: true, target: null, marks: [] })),
  focusReconLeftItem: vi.fn(),
  getIssueHighlightPos: vi.fn(),
  scrollToHighlightTarget: vi.fn(),
  clearIssueHighlights: vi.fn(),
}))

vi.mock('../reconLocate', () => ({
  nextLeftItemIndex: vi.fn((i: number, len: number, dir: number) => (i + dir + len) % len),
  shortUfaKey: vi.fn((k: string) => k),
}))

vi.mock('../mockData', () => ({
  loadMockData: vi.fn(),
}))

vi.mock('../formatExtractLog', () => ({
  LAST_OPENED_REPORT_KEY: 'lastOpenedReportId',
  MOCK_WORKBENCH_REPORT_ID: 'mock-workbench-report',
}))

vi.mock('../auditPanelClassification', () => ({
  buildAuditPanelModel: vi.fn(() => ({
    issues: [],
    text: [],
    tabs: [],
    invalidCount: 0,
  })),
  filterUfaReconciliations: vi.fn((items: any[]) => items),
  isActionableStatus: vi.fn(() => true),
  isUfaExtractDiagnostic: vi.fn(() => false),
  mapLegacyCrossRowToCrossPanelRow: vi.fn((r: any) => r),
  mapMatrixRowToComparisonPanelRow: vi.fn((r: any) => r),
  mapUfaCrossResultToCrossPanelRow: vi.fn((r: any) => r),
  resolvePanelResourceStatus: vi.fn(() => 'empty'),
}))

import { useAuditWorkbench } from '../useAuditWorkbench'
import { getCurrentAuditingReport, submitReview } from '@/api/report'
import { LAST_OPENED_REPORT_KEY } from '../formatExtractLog'
import { clearIssueHighlights, focusIssueHighlight } from '../highlight'

const TestComponent = defineComponent({
  setup() {
    const workbench = useAuditWorkbench()
    return {
      workbench: reactive(workbench),
      rawRefs: { contentRef: workbench.contentRef },
    }
  },
  render() {
    return h('div', { ref: this.rawRefs.contentRef })
  },
})

const BannerTestComponent = defineComponent({
  setup() {
    const {
      mockMode,
      isRecentReport,
      inboxWaitingCount,
    } = useAuditWorkbench()
    return { mockMode, isRecentReport, inboxWaitingCount }
  },
  render() {
    return h('div', [
      this.isRecentReport && !this.mockMode
        ? h('div', { class: 'recent-banner' }, [
            'Inbox 暂无待复核报告，已加载您最近查看的报告。',
            this.inboxWaitingCount > 0 ? `还有 ${this.inboxWaitingCount} 份在审核中。` : null,
          ])
        : null,
    ])
  },
})

async function mountWorkbench() {
  const wrapper = mount(TestComponent)
  await nextTick()
  if (vi.isFakeTimers()) {
    await vi.advanceTimersByTimeAsync(10)
  } else {
    await new Promise((resolve) => setTimeout(resolve, 10))
  }
  return wrapper
}

async function settle() {
  await nextTick()
  await new Promise((resolve) => setTimeout(resolve, 10))
  await nextTick()
}

async function mountBanner() {
  const wrapper = mount(BannerTestComponent)
  await nextTick()
  await new Promise((resolve) => setTimeout(resolve, 10))
  return wrapper
}

function resetInboxMock() {
  vi.mocked(getCurrentAuditingReport).mockReset()
}

describe('useAuditWorkbench inbox logic', () => {
  beforeEach(() => {
    vi.clearAllMocks()
    localStorage.clear()
    Object.keys(routeQuery).forEach((k) => { delete routeQuery[k] })
    Object.keys(routeParams).forEach((k) => { delete routeParams[k] })
    auditStore.issues = []
    auditStore.issuesError = null
    resetInboxMock()
    mockLoadReport.mockReset().mockResolvedValue(undefined)
    mockLoadContent.mockReset().mockResolvedValue(undefined)
    mockLoadIssues.mockReset().mockResolvedValue(undefined)
    vi.mocked(focusIssueHighlight).mockReset()
    vi.mocked(focusIssueHighlight).mockReturnValue({ ok: true, containerFocused: true, target: null, marks: [] })
  })

  it('用例 1：handleIssueAction maps AI action labels to backend statuses', async () => {
    vi.mocked(getCurrentAuditingReport).mockResolvedValue({ reportId: null, inProgressCount: 0, pendingReviewCount: 0 })
    const wrapper = await mountWorkbench()
    await wrapper.vm.workbench.handleIssueAction('issue-1', '已采纳')
    expect(mockHandleIssue).toHaveBeenCalledWith('issue-1', '已确认')

    await wrapper.vm.workbench.handleIssueAction('issue-2', '已拒绝')
    expect(mockHandleIssue).toHaveBeenCalledWith('issue-2', '已驳回')

    await wrapper.vm.workbench.handleIssueAction('issue-3', '已忽略')
    expect(mockHandleIssue).toHaveBeenCalledWith('issue-3', '已忽略')
  })

  it('用例 2a：提交复核成功且 Inbox 还有下一份 → push 到下一份', async () => {
    routeQuery.reportId = 'r1'
    vi.mocked(getCurrentAuditingReport).mockResolvedValueOnce({ reportId: 'r-next', inProgressCount: 1, pendingReviewCount: 0 })

    const toast = { success: vi.fn(), error: vi.fn() }
    const wrapper = await mountWorkbench()
    await wrapper.vm.workbench.handleSubmitReview(
      { reviewer: 'alice', conclusion: 'pass', comment: '' },
      toast,
    )

    expect(submitReview).toHaveBeenCalledWith('r1', { reviewer: 'alice', conclusion: 'pass', comment: undefined })
    expect(pushSpy).toHaveBeenCalledWith({ path: '/audit', query: { reportId: 'r-next' } })
    expect(toast.success).toHaveBeenCalledWith('提交复核成功，已打开下一份')
    expect(toast.error).not.toHaveBeenCalled()
  })

  it('用例 2b：提交复核成功但 Inbox 已空 → toast 含「Inbox 已空」', async () => {
    routeQuery.reportId = 'r1'
    vi.mocked(getCurrentAuditingReport).mockResolvedValueOnce({ reportId: null, inProgressCount: 0, pendingReviewCount: 0 })

    const toast = { success: vi.fn(), error: vi.fn() }
    const wrapper = await mountWorkbench()
    await wrapper.vm.workbench.handleSubmitReview(
      { reviewer: 'bob', conclusion: 'pass', comment: '' },
      toast,
    )

    expect(pushSpy).not.toHaveBeenCalled()
    expect(toast.success).toHaveBeenCalledWith('提交复核成功。Inbox 已空')
  })

  it('用例 2b-var：提交复核成功且无下一份但还有在审 → toast 含「还有 N 份在审核中」', async () => {
    routeQuery.reportId = 'r1'
    vi.mocked(getCurrentAuditingReport).mockResolvedValueOnce({ reportId: null, inProgressCount: 3, pendingReviewCount: 0 })

    const toast = { success: vi.fn(), error: vi.fn() }
    const wrapper = await mountWorkbench()
    await wrapper.vm.workbench.handleSubmitReview(
      { reviewer: 'carol', conclusion: 'pass', comment: '' },
      toast,
    )

    expect(pushSpy).not.toHaveBeenCalled()
    expect(toast.success).toHaveBeenCalledWith('提交复核成功。还有 3 份在审核中')
  })

  it('用例 4-var：非 mock 态 Inbox 为空且还有在审报告时，recent-banner 显示等待份数', async () => {
    localStorage.setItem(LAST_OPENED_REPORT_KEY, 'r-last')
    vi.mocked(getCurrentAuditingReport).mockResolvedValue({ reportId: null, inProgressCount: 5, pendingReviewCount: 0 })

    const wrapper = await mountBanner()
    expect(wrapper.vm.isRecentReport).toBe(true)
    expect(wrapper.vm.mockMode).toBe(false)
    expect(wrapper.vm.inboxWaitingCount).toBe(5)
    expect(wrapper.find('.recent-banner').text()).toContain('还有 5 份在审核中')
  })

  it('selects the route issue on /audit/:reportId?issueId= after content and issues are ready', async () => {
    routeParams.reportId = 'r1'
    routeQuery.issueId = 'i-text'
    auditStore.issues = [{ id: 'i-text', section: 'sec_1', highlightPos: { nodeId: 'sec_1' } }]
    const wrapper = await mountWorkbench()
    await nextTick()
    expect(auditStore.selectIssue).toHaveBeenCalledWith('i-text')
    expect(focusIssueHighlight).toHaveBeenCalledWith(
      expect.anything(), expect.objectContaining({ id: 'i-text' }), expect.anything(),
    )
    expect(wrapper.vm.workbench.viewMode).toBe('original')
  })

  it('warns when the section is found but the exact quote is not', async () => {
    auditStore.issues = [{ id: 'i-text', section: 'sec_1', highlightPos: { nodeId: 'sec_1' } }]
    vi.mocked(focusIssueHighlight).mockReturnValue({
      ok: false, containerFocused: true, reason: 'quote-not-found', target: null, marks: [],
    })
    const wrapper = await mountWorkbench()
    await wrapper.vm.workbench.selectIssue('i-text')
    expect(toast.warning).toHaveBeenCalledWith('未精确定位到原句，已定位至所属章节')
  })

  it('retries only when the container is not focused', async () => {
    auditStore.issues = [{ id: 'i-text', section: 'sec_1', highlightPos: { nodeId: 'sec_1' } }]
    vi.useFakeTimers()
    try {
      vi.mocked(focusIssueHighlight)
        .mockReturnValueOnce({ ok: false, containerFocused: false, reason: 'no-anchor', target: null, marks: [] })
        .mockReturnValueOnce({ ok: true, containerFocused: true, target: null, marks: [] })
      const wrapper = await mountWorkbench()
      const pending = wrapper.vm.workbench.selectIssue('i-text')
      await vi.advanceTimersByTimeAsync(120)
      await pending
      expect(focusIssueHighlight).toHaveBeenCalledTimes(2)
    } finally {
      vi.useRealTimers()
    }
  })

  it('warns without treating a persistent no-anchor as quote-not-found', async () => {
    auditStore.issues = [{ id: 'i-text', section: 'sec_1', highlightPos: { nodeId: 'sec_1' } }]
    vi.mocked(focusIssueHighlight).mockReturnValue({
      ok: false, containerFocused: true, reason: 'no-anchor', target: null, marks: [],
    })
    const wrapper = await mountWorkbench()
    await wrapper.vm.workbench.selectIssue('i-text')
    expect(toast.warning).toHaveBeenCalledWith('未在原文中找到该问题所属章节')
    expect(toast.warning).not.toHaveBeenCalledWith('未精确定位到原句，已定位至所属章节')
  })

  it('consumes same-report issueId changes A→B and switches back to the original view', async () => {
    routeQuery.reportId = 'r1'
    routeQuery.issueId = 'i-a'
    auditStore.issues = [
      { id: 'i-a', section: 'sec_1', highlightPos: { nodeId: 'sec_1' } },
      { id: 'i-b', section: 'sec_2', highlightPos: { nodeId: 'sec_2' } },
    ]
    const wrapper = await mountWorkbench()
    await settle()
    expect(auditStore.selectIssue).toHaveBeenLastCalledWith('i-a')
    expect(focusIssueHighlight).toHaveBeenLastCalledWith(
      expect.anything(), expect.objectContaining({ id: 'i-a' }), 'sec_1',
    )

    wrapper.vm.workbench.viewMode = 'structured'
    await nextTick()

    routeQuery.issueId = 'i-b'
    await settle()
    expect(auditStore.selectIssue).toHaveBeenCalledTimes(2)
    expect(auditStore.selectIssue).toHaveBeenLastCalledWith('i-b')
    expect(focusIssueHighlight).toHaveBeenLastCalledWith(
      expect.anything(), expect.objectContaining({ id: 'i-b' }), 'sec_2',
    )
    expect(wrapper.vm.workbench.viewMode).toBe('original')
    expect(toast.warning).not.toHaveBeenCalled()
  })

  it('defers cross-report issueId consumption until the new report issues are ready', async () => {
    routeParams.reportId = 'r1'
    routeQuery.issueId = 'i-a'
    auditStore.issues = [{ id: 'i-a', section: 'sec_1', highlightPos: { nodeId: 'sec_1' } }]
    await mountWorkbench()
    await settle()
    expect(auditStore.selectIssue).toHaveBeenLastCalledWith('i-a')

    auditStore.selectIssue.mockClear()
    toast.warning.mockClear()
    mockLoadIssues.mockImplementationOnce(async (rid: string) => {
      expect(rid).toBe('r2')
      auditStore.issues = [{ id: 'i-b', section: 'sec_2', highlightPos: { nodeId: 'sec_2' } }]
    })

    routeParams.reportId = 'r2'
    routeQuery.issueId = 'i-b'
    await settle()

    expect(auditStore.selectIssue).toHaveBeenCalledTimes(1)
    expect(auditStore.selectIssue).toHaveBeenCalledWith('i-b')
    expect(toast.warning).not.toHaveBeenCalledWith('未找到指定的问题，可能已删除或不属于当前报告')
    expect(focusIssueHighlight).toHaveBeenLastCalledWith(
      expect.anything(), expect.objectContaining({ id: 'i-b' }), 'sec_2',
    )
  })

  it('does not let a superseded report open consume the newer route issueId when opens overlap', async () => {
    routeParams.reportId = 'r1'
    routeQuery.issueId = 'i-a'
    auditStore.issues = [{ id: 'i-a', section: 'sec_1', highlightPos: { nodeId: 'sec_1' } }]
    await mountWorkbench()
    await settle()
    expect(auditStore.selectIssue).toHaveBeenLastCalledWith('i-a')

    auditStore.selectIssue.mockClear()
    vi.mocked(focusIssueHighlight).mockClear()
    toast.warning.mockClear()

    let releaseR2Issues: () => void = () => {}
    let releaseR3Issues: () => void = () => {}
    mockLoadIssues.mockImplementation((rid: string) => {
      if (rid === 'r2') {
        return new Promise<void>((resolve) => {
          releaseR2Issues = () => {
            auditStore.issues = [{ id: 'i-b', section: 'sec_2', highlightPos: { nodeId: 'sec_2' } }]
            resolve()
          }
        })
      }
      if (rid === 'r3') {
        return new Promise<void>((resolve) => {
          releaseR3Issues = () => {
            auditStore.issues = [{ id: 'i-c', section: 'sec_3', highlightPos: { nodeId: 'sec_3' } }]
            resolve()
          }
        })
      }
      return Promise.resolve()
    })

    // 打开 r2?issueId=i-b，r2 仍在加载时切到 r3?issueId=i-c（两次打开重叠，r3 持有加载）
    routeParams.reportId = 'r2'
    routeQuery.issueId = 'i-b'
    await settle()
    expect(mockLoadIssues).toHaveBeenCalledWith('r2')

    routeParams.reportId = 'r3'
    routeQuery.issueId = 'i-c'
    await settle()
    expect(mockLoadIssues).toHaveBeenCalledWith('r3')

    // r2 的加载先结束（此时已被 r3 取代）：不得消费当前路由的 i-c，也不得误报「未找到指定的问题」
    releaseR2Issues()
    await settle()
    expect(auditStore.selectIssue).not.toHaveBeenCalled()
    expect(focusIssueHighlight).not.toHaveBeenCalled()
    expect(toast.warning).not.toHaveBeenCalledWith('未找到指定的问题，可能已删除或不属于当前报告')

    // r3 就绪后 i-c 被消费并选中恰好一次
    releaseR3Issues()
    await settle()
    expect(auditStore.selectIssue).toHaveBeenCalledTimes(1)
    expect(auditStore.selectIssue).toHaveBeenCalledWith('i-c')
    expect(focusIssueHighlight).toHaveBeenCalledTimes(1)
    expect(focusIssueHighlight).toHaveBeenCalledWith(
      expect.anything(), expect.objectContaining({ id: 'i-c' }), 'sec_3',
    )
    expect(toast.warning).not.toHaveBeenCalledWith('未找到指定的问题，可能已删除或不属于当前报告')
  })

  it('drops a stale selection when a newer selectIssue supersedes it', async () => {
    routeParams.reportId = 'r1'
    auditStore.issues = [
      { id: 'i-a', section: 'sec_1', highlightPos: { nodeId: 'sec_1' } },
      { id: 'i-b', section: 'sec_2', highlightPos: { nodeId: 'sec_2' } },
    ]
    const wrapper = await mountWorkbench()

    let releaseFirstLoad: () => void = () => {}
    mockLoadContent
      .mockImplementationOnce(() => new Promise<void>((resolve) => { releaseFirstLoad = resolve }))
      .mockResolvedValue(undefined)

    const first = wrapper.vm.workbench.selectIssue('i-a')
    await nextTick()
    const second = wrapper.vm.workbench.selectIssue('i-b')
    await settle()
    releaseFirstLoad()
    const firstResult = await first
    const secondResult = await second

    expect(firstResult).toMatchObject({
      ok: false, containerFocused: false, reason: 'superseded', target: null, marks: [],
    })
    expect(secondResult).toMatchObject({ ok: true, containerFocused: true })
    expect(focusIssueHighlight).toHaveBeenCalledTimes(1)
    expect(focusIssueHighlight).toHaveBeenCalledWith(
      expect.anything(), expect.objectContaining({ id: 'i-b' }), 'sec_2',
    )
    expect(auditStore.selectIssue).toHaveBeenLastCalledWith('i-b')
  })

  it('rejects an unknown issue id without selecting it or touching highlighting', async () => {
    auditStore.issues = [{ id: 'i-text', section: 'sec_1', highlightPos: { nodeId: 'sec_1' } }]
    const wrapper = await mountWorkbench()

    const result = await wrapper.vm.workbench.selectIssue('missing-id')

    expect(result).toMatchObject({
      ok: false, containerFocused: false, reason: 'issue-not-found', target: null, marks: [],
    })
    expect(auditStore.selectIssue).not.toHaveBeenCalled()
    expect(focusIssueHighlight).not.toHaveBeenCalled()
    expect(clearIssueHighlights).toHaveBeenCalledTimes(1)
    expect(toast.warning).toHaveBeenCalledWith('未找到指定的问题，可能已删除或不属于当前报告')
  })

  it('retries once and still warns when no anchor resolves', async () => {
    auditStore.issues = [{ id: 'i-text', section: 'sec_1', highlightPos: { nodeId: 'sec_1' } }]
    vi.mocked(focusIssueHighlight).mockReturnValue({
      ok: false, containerFocused: false, reason: 'no-anchor', target: null, marks: [],
    })
    vi.useFakeTimers()
    try {
      const wrapper = await mountWorkbench()
      const pending = wrapper.vm.workbench.selectIssue('i-text')
      await vi.advanceTimersByTimeAsync(120)
      const result = await pending
      expect(focusIssueHighlight).toHaveBeenCalledTimes(2)
      expect(result).toMatchObject({ ok: false, containerFocused: false, reason: 'no-anchor' })
      expect(toast.warning).toHaveBeenCalledWith('未在原文中找到该问题所属章节')
      expect(toast.warning).not.toHaveBeenCalledWith('未精确定位到原句，已定位至所属章节')
    } finally {
      vi.useRealTimers()
    }
  })

  it('does not warn issue-not-found when the issues request failed', async () => {
    routeParams.reportId = 'r1'
    routeQuery.issueId = 'i-text'
    auditStore.issues = []
    auditStore.issuesError = '加载问题列表失败'
    await mountWorkbench()
    await settle()
    expect(auditStore.selectIssue).not.toHaveBeenCalled()
    expect(toast.warning).not.toHaveBeenCalled()
  })

  it('clears highlights and invalidates pending selections on unmount', async () => {
    routeParams.reportId = 'r1'
    auditStore.issues = [{ id: 'i-text', section: 'sec_1', highlightPos: { nodeId: 'sec_1' } }]
    const wrapper = await mountWorkbench()

    let releaseLoad: () => void = () => {}
    mockLoadContent.mockImplementationOnce(() => new Promise<void>((resolve) => { releaseLoad = resolve }))

    const pending = wrapper.vm.workbench.selectIssue('i-text')
    await nextTick()
    wrapper.unmount()
    await nextTick()
    releaseLoad()
    const result = await pending

    expect(result).toMatchObject({ ok: false, containerFocused: false, reason: 'superseded' })
    expect(focusIssueHighlight).not.toHaveBeenCalled()
    expect(clearIssueHighlights).toHaveBeenCalled()
  })

  it('invalidates in-flight report opening on unmount, resets route issue gate on clear, and handles special IDs safely', async () => {
    routeParams.reportId = 'r1'
    let releaseReport: () => void = () => {}
    mockLoadReport.mockImplementationOnce(() => new Promise<void>((resolve) => { releaseReport = resolve }))
    const wrapper1 = await mountWorkbench()
    await nextTick()
    wrapper1.unmount()
    await nextTick()
    releaseReport()
    await settle()
    expect(localStorage.getItem('huaan_last_opened_report_id')).toBeNull()

    routeQuery.issueId = 'issue-repeat'
    auditStore.issues = [{ id: 'issue-repeat', section: 'sec_1', highlightPos: { nodeId: 'sec_1' } }]
    const wrapper2 = await mountWorkbench()
    await settle()
    expect(auditStore.selectIssue).toHaveBeenCalledTimes(1)

    routeQuery.issueId = ''
    await settle()
    routeQuery.issueId = 'issue-repeat'
    await settle()
    expect(auditStore.selectIssue).toHaveBeenCalledTimes(2)

    const fakeTarget = document.createElement('span')
    fakeTarget.setAttribute('data-issue-ids', 'issue-"special[1]')
    expect(() => wrapper2.vm.workbench.handleContentClick({ target: fakeTarget } as unknown as MouseEvent)).not.toThrow()
    expect(() => wrapper2.vm.workbench.handleContentClick({ target: document.createTextNode('txt') } as unknown as MouseEvent)).not.toThrow()
  })
})
