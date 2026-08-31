import { describe, it, expect, vi, beforeEach } from 'vitest'
import { defineComponent, h, nextTick } from 'vue'
import { mount, config } from '@vue/test-utils'

config.global.stubs = {
  SubmitReviewModal: true,
  VersionHistoryModal: true,
}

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
const routeQuery: Record<string, string> = {}
vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushSpy }),
  useRoute: () => ({ query: routeQuery, params: {} }),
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

vi.mock('@/stores/audit', () => ({
  useAuditStore: () => ({
    report: { id: 'r1', auditVerdict: null },
    issues: [],
    documentTree: [],
    contentHtml: '',
    loading: false,
    error: null,
    issuesError: null,
    auditRunning: false,
    auditProgress: 0,
    selectedSectionId: null,
    selectedIssueId: null,
    issuesTotal: 0,
    handleIssue: mockHandleIssue,
    loadReport: mockLoadReport,
    loadContent: mockLoadContent,
    loadIssues: mockLoadIssues,
    setWorkbenchReportId: mockSetWorkbenchReportId,
    setRobotPanelIssueStats: vi.fn(),
  }),
}))

vi.mock('@/stores/app', () => ({
  useAppStore: () => ({
    toggleRobotChat: vi.fn(),
  }),
}))

vi.mock('./highlight', () => ({
  flashIssueTarget: vi.fn(),
  focusIssueHighlight: vi.fn(),
  focusReconLeftItem: vi.fn(),
  getIssueHighlightPos: vi.fn(),
  scrollToHighlightTarget: vi.fn(),
}))

vi.mock('./reconLocate', () => ({
  nextLeftItemIndex: vi.fn((i: number, len: number, dir: number) => (i + dir + len) % len),
  shortUfaKey: vi.fn((k: string) => k),
}))

vi.mock('./mockData', () => ({
  loadMockData: vi.fn(),
}))

vi.mock('./formatExtractLog', () => ({
  LAST_OPENED_REPORT_KEY: 'lastOpenedReportId',
  MOCK_WORKBENCH_REPORT_ID: 'mock-workbench-report',
}))

vi.mock('./auditPanelClassification', () => ({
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

const TestComponent = defineComponent({
  setup() {
    const workbench = useAuditWorkbench()
    return { workbench }
  },
  render() {
    return h('div')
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
  await new Promise((resolve) => setTimeout(resolve, 10))
  return wrapper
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
    resetInboxMock()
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
})
