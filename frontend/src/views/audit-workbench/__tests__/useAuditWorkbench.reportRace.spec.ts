import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { defineComponent, h, nextTick, reactive } from 'vue'
import { mount, config, enableAutoUnmount } from '@vue/test-utils'
import { setActivePinia, createPinia } from 'pinia'
import type {
  Issue,
  IssueListResponse,
  ReconciliationMatrixRow,
  Report,
  ReportContent,
  UfaReconciliationsResponse,
  UfaReconciliationScope,
} from '@/api/report'

const toast = { warning: vi.fn(), info: vi.fn(), success: vi.fn(), error: vi.fn() }

config.global.stubs = { SubmitReviewModal: true, VersionHistoryModal: true }
config.global.provide = { ...(config.global.provide ?? {}), toast }
enableAutoUnmount(afterEach)

const pushSpy = vi.fn()
const routeQuery = reactive<Record<string, string>>({})
const routeParams = reactive<Record<string, string>>({})

vi.mock('vue-router', () => ({
  useRouter: () => ({ push: pushSpy }),
  useRoute: () => ({ query: routeQuery, params: routeParams }),
}))

vi.mock('@/api/report', () => ({
  getReport: vi.fn(),
  getReportContent: vi.fn(),
  getAllIssues: vi.fn(),
  triggerAudit: vi.fn(),
  getTaskProgress: vi.fn(),
  getReconciliationMatrix: vi.fn(),
  getCrossPeriod: vi.fn(),
  getUfaSummary: vi.fn(),
  getUfaFields: vi.fn(),
  getUfaReconciliations: vi.fn(),
  getCurrentAuditingReport: vi.fn(),
  submitReview: vi.fn(),
  downloadReport: vi.fn(),
}))

vi.mock('@/api/issue', () => ({ updateIssueStatus: vi.fn() }))
vi.mock('@/api/robot', () => ({
  sendRobotMessage: vi.fn(),
  getChatHistory: vi.fn().mockResolvedValue({ messages: [] }),
  getChatSessions: vi.fn().mockResolvedValue({ sessions: [] }),
  deleteChatSession: vi.fn(),
}))
vi.mock('@/api/analytics', () => ({ getSummary: vi.fn() }))
vi.mock('@/stores/app', () => ({
  useAppStore: () => ({ toggleRobotChat: vi.fn(), refreshAuditingCount: vi.fn() }),
}))
vi.mock('@/router', () => ({
  default: { currentRoute: { value: { path: '/audit', query: {}, params: {} } } },
}))

vi.mock('../highlight', () => ({
  clearIssueHighlights: vi.fn(),
  flashIssueTarget: vi.fn(),
  focusIssueHighlight: vi.fn(() => ({ ok: true, containerFocused: true, target: null, marks: [] })),
  focusReconLeftItem: vi.fn(() => true),
  scrollToHighlightTarget: vi.fn(),
  findHighlightTarget: vi.fn(() => null),
}))

vi.mock('../mockData', () => ({ loadMockData: vi.fn() }))

import { useAuditWorkbench } from '../useAuditWorkbench'
import { useAuditStore } from '@/stores/audit'
import {
  getAllIssues,
  getCurrentAuditingReport,
  getCrossPeriod,
  getReconciliationMatrix,
  getReport,
  getReportContent,
  getUfaFields,
  getUfaReconciliations,
  getUfaSummary,
} from '@/api/report'
import { triggerAudit, getTaskProgress } from '@/api/report'
import { clearIssueHighlights, focusIssueHighlight, scrollToHighlightTarget } from '../highlight'
import { loadMockData } from '../mockData'
import { LAST_OPENED_REPORT_KEY } from '../formatExtractLog'

let workbench!: ReturnType<typeof useAuditWorkbench>

const TestComponent = defineComponent({
  setup() {
    workbench = useAuditWorkbench()
    return { rawRefs: { contentRef: workbench.contentRef } }
  },
  render() {
    return h('div', { ref: this.rawRefs.contentRef })
  },
})

interface Deferred<T> {
  promise: Promise<T>
  resolve: (value: T) => void
  reject: (reason: unknown) => void
}

function defer<T>(): Deferred<T> {
  let resolve!: (value: T) => void
  let reject!: (reason: unknown) => void
  const promise = new Promise<T>((res, rej) => {
    resolve = res
    reject = rej
  })
  return { promise, resolve, reject }
}

function reportPayload(rid: string): Report {
  return {
    id: rid,
    fund: { id: `f-${rid}`, code: '000001', name: `基金 ${rid}`, type: null, manager: null },
    reportType: '季报',
    periodEnd: '2026-03-31',
    status: '待审核',
    version: '1',
    fileUrl: null,
    documentTree: [{ id: `${rid}-sec1`, title: '一、重要提示', level: 1, pageNumber: 1, children: [] }],
    issueSummary: { danger: 0, warning: 1, info: 0, skip: 0 },
    handler: null,
    createdAt: null,
    auditVerdict: null,
  }
}

function contentPayload(rid: string): ReportContent {
  return {
    reportId: rid,
    sectionId: null,
    contentHtml: `<div data-node-id="${rid}-sec1">${rid} 正文</div>`,
    totalSections: Number(rid.replace(/\D/g, '')) || 1,
    totalChars: (Number(rid.replace(/\D/g, '')) || 1) * 100,
  }
}

function issuePayload(rid: string): Issue {
  return {
    id: `${rid}-issue`,
    reportId: rid,
    severity: 'warning',
    section: `${rid}-sec1`,
    sectionTitle: '一、重要提示',
    title: `问题 ${rid}`,
    description: '描述',
    ruleId: null,
    highlightPos: { type: 'text', nodeId: `${rid}-sec1`, quote: `${rid} 正文` },
    status: '待处理',
    handler: null,
    handledAt: null,
    createdAt: null,
  }
}

function issuesPayload(rid: string): IssueListResponse {
  return { total: 1, page: 1, pageSize: 100, items: [issuePayload(rid)] }
}

function matrixRow(rid: string): ReconciliationMatrixRow {
  return {
    ruleCode: `M-${rid}`,
    field: `字段 ${rid}`,
    left: { source: 'report', field: 'x', value: 1 },
    right: { source: 'sec3', field: 'x', value: 1 },
    delta: 0,
    status: 'pass',
  }
}

function ufaResponse(rid: string, scope: UfaReconciliationScope): UfaReconciliationsResponse {
  return {
    reportId: rid,
    runId: null,
    scope,
    results: [
      {
        id: `${rid}-${scope}`,
        ruleCode: `UFA-${rid}-${scope}`,
        ruleName: `规则 ${rid} ${scope}`,
        formula: 'a=b',
        status: 'pass',
        severity: 'info',
        leftValue: '1',
        rightValue: '1',
        diffValue: null,
        message: null,
        missingFields: [],
        placeholderFields: [],
        valueOrigin: 'real',
        leftItems: [],
      },
    ],
  }
}

async function settle() {
  await nextTick()
  await new Promise((resolve) => setTimeout(resolve, 10))
  await nextTick()
}

async function mountWorkbench() {
  const wrapper = mount(TestComponent)
  await settle()
  return wrapper
}

function clearRoute() {
  Object.keys(routeQuery).forEach((k) => { delete routeQuery[k] })
  Object.keys(routeParams).forEach((k) => { delete routeParams[k] })
}

describe('useAuditWorkbench 跨报告竞态（真实 store）', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
    clearRoute()
    vi.mocked(focusIssueHighlight)
      .mockReset()
      .mockReturnValue({ ok: true, containerFocused: true, target: null, marks: [] })
    vi.mocked(getReport).mockImplementation(async (rid: string) => reportPayload(rid))
    vi.mocked(getReportContent).mockImplementation(async (rid: string) => contentPayload(rid))
    vi.mocked(getAllIssues).mockImplementation(async (rid: string) => issuesPayload(rid))
    vi.mocked(getReconciliationMatrix).mockImplementation(async (rid: string) => [matrixRow(rid)])
    vi.mocked(getCrossPeriod).mockResolvedValue({ previousReportId: null, rows: [] })
    vi.mocked(getUfaSummary).mockImplementation(async (rid: string) => ({
      available: true,
      channelUSupported: true,
      extractionEngine: `engine-${rid}`,
    }))
    vi.mocked(getUfaFields).mockImplementation(async (rid: string) => ({
      reportId: rid,
      runId: null,
      fields: [
        {
          category: `分类 ${rid}`,
          ufaAddress: 'addr',
          label: 'label',
          rawValue: '1',
          numericValue: 1,
          sourceTableIndex: 0,
          sourceRow: 0,
          sourceCol: 0,
        },
      ],
    }))
    vi.mocked(getUfaReconciliations).mockImplementation(
      async (rid: string, scope?: UfaReconciliationScope) => ufaResponse(rid, scope ?? 'current'),
    )
    vi.mocked(getCurrentAuditingReport).mockResolvedValue({
      reportId: null,
      inProgressCount: 0,
      pendingReviewCount: 0,
    })
  })

  it('丢弃被取代报告的迟到正文：r3 全量就绪后释放 r2 的 getReportContent', async () => {
    const r2Content = defer<ReportContent>()
    vi.mocked(getReportContent).mockImplementation((rid: string) =>
      rid === 'r2' ? r2Content.promise : Promise.resolve(contentPayload(rid)),
    )

    routeParams.reportId = 'r2'
    await mountWorkbench()
    expect(getReportContent).toHaveBeenCalledWith('r2', undefined)

    routeParams.reportId = 'r3'
    await settle()
    const store = useAuditStore()
    expect(store.report?.id).toBe('r3')
    expect(store.contentHtml).toContain('r3 正文')

    r2Content.resolve(contentPayload('r2'))
    await settle()

    expect(store.contentHtml).toContain('r3 正文')
    expect(store.contentHtml).not.toContain('r2 正文')
    expect(store.contentTotalChars).toBe(300)
    expect(store.contentTotalSections).toBe(3)
    expect(store.report?.id).toBe('r3')
    expect(store.issues.map((i) => i.id)).toEqual(['r3-issue'])
  })

  it('迟到 getReport 与迟到正文都不得造成「标题 r3 + 正文 r2」混合态', async () => {
    const r2Report = defer<Report>()
    const r2Content = defer<ReportContent>()
    vi.mocked(getReport).mockImplementation((rid: string) =>
      rid === 'r2' ? r2Report.promise : Promise.resolve(reportPayload(rid)),
    )
    vi.mocked(getReportContent).mockImplementation((rid: string) =>
      rid === 'r2' ? r2Content.promise : Promise.resolve(contentPayload(rid)),
    )

    routeParams.reportId = 'r2'
    await mountWorkbench()
    routeParams.reportId = 'r3'
    await settle()

    const store = useAuditStore()
    expect(store.report?.id).toBe('r3')

    // r2 的报告元数据先于 r3 的正文返回（此时 r3 已是当前报告）
    r2Report.resolve(reportPayload('r2'))
    await settle()
    expect(store.report?.id).toBe('r3')
    expect(store.documentTree.map((n) => n.id)).toEqual(['r3-sec1'])

    r2Content.resolve(contentPayload('r2'))
    await settle()
    expect(store.report?.id).toBe('r3')
    expect(store.contentHtml).toContain('r3 正文')
    expect(store.contentHtml).not.toContain('r2 正文')
  })

  it('旧打开在新报告就绪后成功：不得改写当前报告身份与最近报告键', async () => {
    const r2Report = defer<Report>()
    vi.mocked(getReport).mockImplementation((rid: string) =>
      rid === 'r2' ? r2Report.promise : Promise.resolve(reportPayload(rid)),
    )

    routeParams.reportId = 'r2'
    await mountWorkbench()
    routeParams.reportId = 'r3'
    await settle()
    const store = useAuditStore()
    expect(localStorage.getItem(LAST_OPENED_REPORT_KEY)).toBe('r3')
    expect(store.workbenchReportId).toBe('r3')

    r2Report.resolve(reportPayload('r2'))
    await settle()

    expect(workbench.reportId.value).toBe('r3')
    expect(store.workbenchReportId).toBe('r3')
    expect(localStorage.getItem(LAST_OPENED_REPORT_KEY)).toBe('r3')
    expect(workbench.mockMode.value).toBe(false)
    expect(workbench.loadError.value).toBe('')
  })

  it('旧打开在新报告就绪后失败：不得把当前报告切入离线演示', async () => {
    const r2Report = defer<Report>()
    vi.mocked(getReport).mockImplementation((rid: string) =>
      rid === 'r2' ? r2Report.promise : Promise.resolve(reportPayload(rid)),
    )

    routeParams.reportId = 'r2'
    await mountWorkbench()
    routeParams.reportId = 'r3'
    await settle()
    const store = useAuditStore()
    vi.mocked(loadMockData).mockClear()

    r2Report.reject(Object.assign(new Error('HTTP 500'), { response: { status: 500 } }))
    await settle()

    expect(workbench.reportId.value).toBe('r3')
    expect(store.workbenchReportId).toBe('r3')
    expect(localStorage.getItem(LAST_OPENED_REPORT_KEY)).toBe('r3')
    expect(workbench.mockMode.value).toBe(false)
    expect(workbench.loadError.value).toBe('')
    expect(loadMockData).not.toHaveBeenCalled()
  })

  it('report 级 404 进入 catch：不写最近报告键、清除陈旧键、不保留上一份正文', async () => {
    routeParams.reportId = 'r1'
    await mountWorkbench()
    const store = useAuditStore()
    expect(store.contentHtml).toContain('r1 正文')
    expect(localStorage.getItem(LAST_OPENED_REPORT_KEY)).toBe('r1')

    localStorage.setItem(LAST_OPENED_REPORT_KEY, 'r-stale')
    vi.mocked(getReport).mockImplementation((rid: string) =>
      rid === 'r-missing'
        ? Promise.reject(Object.assign(new Error('Request failed with status code 404'), {
            response: { status: 404 },
          }))
        : Promise.resolve(reportPayload(rid)),
    )

    routeParams.reportId = 'r-missing'
    await settle()

    expect(localStorage.getItem(LAST_OPENED_REPORT_KEY)).toBeNull()
    expect(workbench.loadError.value).toBe('加载失败（HTTP 404）')
    expect(workbench.mockMode.value).toBe(true)
    expect(loadMockData).toHaveBeenCalled()
    expect(store.contentHtml).not.toContain('r1 正文')
    expect(store.issues.map((i) => i.id)).not.toContain('r1-issue')
  })

  it('勾稽子请求迟到不得覆盖新报告的比对/当期/跨期结果', async () => {
    const r2Matrix = defer<ReconciliationMatrixRow[]>()
    const r2Current = defer<UfaReconciliationsResponse>()
    const r2Cross = defer<UfaReconciliationsResponse>()
    vi.mocked(getReconciliationMatrix).mockImplementation((rid: string) =>
      rid === 'r2' ? r2Matrix.promise : Promise.resolve([matrixRow(rid)]),
    )
    vi.mocked(getUfaReconciliations).mockImplementation(
      (rid: string, scope?: UfaReconciliationScope) => {
        if (rid === 'r2') return scope === 'cross' ? r2Cross.promise : r2Current.promise
        return Promise.resolve(ufaResponse(rid, scope ?? 'current'))
      },
    )

    routeParams.reportId = 'r2'
    await mountWorkbench()
    expect(getReconciliationMatrix).toHaveBeenCalledWith('r2')

    routeParams.reportId = 'r3'
    await settle()
    expect(workbench.compareResultsNormalized.value[0].field).toBe('字段 r3')

    r2Matrix.resolve([matrixRow('r2')])
    r2Current.resolve(ufaResponse('r2', 'current'))
    r2Cross.resolve(ufaResponse('r2', 'cross'))
    await settle()

    expect(workbench.compareResultsNormalized.value.map((r) => r.field)).toEqual(['字段 r3'])
    expect(workbench.ufaCurrentResults.value.map((r) => r.id)).toEqual(['r3-current'])
    expect(workbench.ufaCrossResults.value.map((r) => r.id)).toEqual(['r3-cross'])
    expect(workbench.crossResultsNormalized.value.map((r) => r.ruleCode)).toEqual(['UFA-r3-cross'])
    expect(workbench.comparisonLoading.value).toBe(false)
    expect(workbench.currentLoading.value).toBe(false)
    expect(workbench.crossLoading.value).toBe(false)
  })

  it('UFA 摘要与字段迟到不得覆盖新报告', async () => {
    const r2Summary = defer<Awaited<ReturnType<typeof getUfaSummary>>>()
    const r2Fields = defer<Awaited<ReturnType<typeof getUfaFields>>>()
    vi.mocked(getUfaSummary).mockImplementation((rid: string) =>
      rid === 'r2'
        ? r2Summary.promise
        : Promise.resolve({ available: true, channelUSupported: true, extractionEngine: `engine-${rid}` }),
    )
    vi.mocked(getUfaFields).mockImplementation((rid: string) =>
      rid === 'r2'
        ? r2Fields.promise
        : Promise.resolve({
            reportId: rid,
            runId: null,
            fields: [
              {
                category: `分类 ${rid}`,
                ufaAddress: 'addr',
                label: 'label',
                rawValue: '1',
                numericValue: 1,
                sourceTableIndex: 0,
                sourceRow: 0,
                sourceCol: 0,
              },
            ],
          }),
    )

    routeParams.reportId = 'r2'
    await mountWorkbench()
    routeParams.reportId = 'r3'
    await settle()
    expect(workbench.ufaSummary.value?.extractionEngine).toBe('engine-r3')

    r2Summary.resolve({ available: true, channelUSupported: true, extractionEngine: 'engine-r2' })
    r2Fields.resolve({
      reportId: 'r2',
      runId: null,
      fields: [
        {
          category: '分类 r2',
          ufaAddress: 'addr',
          label: 'label',
          rawValue: '1',
          numericValue: 1,
          sourceTableIndex: 0,
          sourceRow: 0,
          sourceCol: 0,
        },
      ],
    })
    await settle()

    expect(workbench.ufaSummary.value?.extractionEngine).toBe('engine-r3')
    expect(workbench.ufaFields.value.map((f) => f.category)).toEqual(['分类 r3'])
  })

  it('r1 的 selectIssue 在途时切到 r2：旧选择不得在 r2 上定位/滚动/toast/写状态', async () => {
    vi.mocked(getReportContent).mockImplementation((rid: string) =>
      Promise.resolve({ ...contentPayload(rid), contentHtml: '' }),
    )
    routeParams.reportId = 'r1'
    await mountWorkbench()
    const store = useAuditStore()

    const pendingContent = defer<ReportContent>()
    vi.mocked(getReportContent).mockImplementation((rid: string) =>
      rid === 'r1' ? pendingContent.promise : Promise.resolve(contentPayload(rid)),
    )
    const pendingSelect = workbench.selectIssue('r1-issue')
    await nextTick()

    vi.mocked(focusIssueHighlight).mockClear()
    vi.mocked(clearIssueHighlights).mockClear()
    toast.warning.mockClear()

    routeParams.reportId = 'r2'
    await settle()
    expect(store.report?.id).toBe('r2')
    expect(store.selectedIssueId).toBeNull()

    pendingContent.resolve(contentPayload('r1'))
    const result = await pendingSelect
    await settle()

    expect(result).toMatchObject({ ok: false, reason: 'superseded' })
    expect(focusIssueHighlight).not.toHaveBeenCalled()
    expect(scrollToHighlightTarget).not.toHaveBeenCalled()
    expect(toast.warning).not.toHaveBeenCalled()
    expect(store.selectedIssueId).toBeNull()
    expect(store.contentHtml).toContain('r2 正文')
  })

  it('冷启动 Inbox 挂起期间路由指定报告：Inbox 返回后不得抢回', async () => {
    const inbox = defer<Awaited<ReturnType<typeof getCurrentAuditingReport>>>()
    vi.mocked(getCurrentAuditingReport).mockReturnValue(inbox.promise)

    await mountWorkbench()
    expect(getCurrentAuditingReport).toHaveBeenCalled()
    expect(getReport).not.toHaveBeenCalled()

    routeParams.reportId = 'r2'
    routeQuery.issueId = 'r2-issue'
    await settle()
    const store = useAuditStore()
    expect(store.report?.id).toBe('r2')
    expect(store.selectedIssueId).toBe('r2-issue')

    inbox.resolve({ reportId: 'r1', inProgressCount: 0, pendingReviewCount: 0 })
    await settle()

    expect(vi.mocked(getReport).mock.calls.map(([rid]) => rid)).toEqual(['r2'])
    expect(store.report?.id).toBe('r2')
    expect(workbench.reportId.value).toBe('r2')
    expect(store.selectedIssueId).toBe('r2-issue')
    expect(localStorage.getItem(LAST_OPENED_REPORT_KEY)).toBe('r2')
  })

  it('Inbox 优先于 localStorage 最近报告', async () => {
    localStorage.setItem(LAST_OPENED_REPORT_KEY, 'r-last')
    vi.mocked(getCurrentAuditingReport).mockResolvedValue({
      reportId: 'r-inbox',
      inProgressCount: 0,
      pendingReviewCount: 0,
    })

    await mountWorkbench()
    expect(vi.mocked(getReport).mock.calls.map(([rid]) => rid)).toEqual(['r-inbox'])
    expect(workbench.isRecentReport.value).toBe(false)
  })

  it('Inbox 晚于路由打开返回：既不打开 Inbox 报告也不回落到最近报告', async () => {
    localStorage.setItem(LAST_OPENED_REPORT_KEY, 'r-last')
    const inbox = defer<Awaited<ReturnType<typeof getCurrentAuditingReport>>>()
    vi.mocked(getCurrentAuditingReport).mockReturnValue(inbox.promise)

    await mountWorkbench()
    routeParams.reportId = 'r2'
    await settle()
    expect(useAuditStore().report?.id).toBe('r2')

    inbox.resolve({ reportId: 'r1', inProgressCount: 2, pendingReviewCount: 0 })
    await settle()

    expect(vi.mocked(getReport).mock.calls.map(([rid]) => rid)).toEqual(['r2'])
    expect(workbench.reportId.value).toBe('r2')
    expect(localStorage.getItem(LAST_OPENED_REPORT_KEY)).toBe('r2')
    expect(workbench.isRecentReport.value).toBe(false)
  })

  it('正文加载失败时表达加载失败，而不是误报章节缺失', async () => {
    vi.mocked(getReportContent).mockImplementation((rid: string) =>
      Promise.resolve({ ...contentPayload(rid), contentHtml: '' }),
    )
    routeParams.reportId = 'r1'
    await mountWorkbench()

    vi.mocked(getReportContent).mockRejectedValue(new Error('加载正文失败'))
    vi.mocked(focusIssueHighlight).mockReturnValue({
      ok: false,
      containerFocused: false,
      reason: 'no-anchor',
      target: null,
      marks: [],
    })

    const result = await workbench.selectIssue('r1-issue')

    expect(toast.warning).not.toHaveBeenCalledWith('未在原文中找到该问题所属章节')
    expect(result.ok).toBe(false)
    expect(result.reason).toBe('content-load-failed')
    expect(useAuditStore().error).toBe('加载正文失败')
  })

  it('纯 recon 无锚点问题不切原文视图、不发章节警告', async () => {
    vi.mocked(getAllIssues).mockImplementation(async (rid: string) => ({
      total: 1,
      page: 1,
      pageSize: 100,
      items: [
        {
          ...issuePayload(rid),
          id: 'i-recon',
          section: '数据稽核',
          sectionTitle: '数据稽核',
          highlightPos: {
            type: 'recon',
            nodeId: '',
            recon: { formula: 'a=b', status: 'fail', ruleCode: 'UFA-1', scope: 'current' },
          },
        },
      ],
    }))
    routeParams.reportId = 'r1'
    await mountWorkbench()
    workbench.viewMode.value = 'structured'
    vi.mocked(focusIssueHighlight).mockClear()
    vi.mocked(focusIssueHighlight).mockReturnValue({
      ok: false,
      containerFocused: false,
      reason: 'no-anchor',
      target: null,
      marks: [],
    })
    toast.warning.mockClear()

    const result = await workbench.selectIssue('i-recon')

    expect(workbench.viewMode.value).toBe('structured')
    expect(toast.warning).not.toHaveBeenCalledWith('未在原文中找到该问题所属章节')
    expect(focusIssueHighlight).not.toHaveBeenCalled()
    expect(result.ok).toBe(false)
    expect(useAuditStore().selectedIssueId).toBe('i-recon')
  })

  it('r1 审核轮询在切到 r3 后完成：store 与 composable 都保持 r3，不以 r1 重载', async () => {
    vi.mocked(triggerAudit).mockResolvedValue({ task_id: 'task-r1' })
    const progress = defer<{ status: string; stages?: { progress: number }[]; error?: string }>()
    vi.mocked(getTaskProgress).mockReturnValue(progress.promise)

    routeParams.reportId = 'r1'
    await mountWorkbench()
    await workbench.startAudit()
    expect(getTaskProgress).toHaveBeenCalledWith('task-r1')

    routeParams.reportId = 'r3'
    await settle()
    const store = useAuditStore()
    expect(store.report?.id).toBe('r3')
    expect(workbench.reportId.value).toBe('r3')

    vi.mocked(getReport).mockClear()
    vi.mocked(getReportContent).mockClear()
    vi.mocked(getAllIssues).mockClear()

    progress.resolve({ status: 'completed', stages: [{ progress: 100 }, { progress: 100 }] })
    await settle()

    expect(workbench.reportId.value).toBe('r3')
    expect(store.report?.id).toBe('r3')
    expect(store.documentTree.map((n) => n.id)).toEqual(['r3-sec1'])
    expect(store.contentHtml).toContain('r3 正文')
    expect(store.issues.map((i) => i.id)).toEqual(['r3-issue'])
    expect(vi.mocked(getReport).mock.calls.map(([rid]) => rid)).not.toContain('r1')
    expect(vi.mocked(getReportContent).mock.calls.map(([rid]) => rid)).not.toContain('r1')
    expect(vi.mocked(getAllIssues).mock.calls.map(([rid]) => rid)).not.toContain('r1')
  })

  it('A、B 同时在审且 A 先完成：B 仍不可重复触发，并在 B 完成时刷新三类勾稽', async () => {
    vi.mocked(triggerAudit).mockImplementation(async (rid: string) => ({ task_id: `task-${rid}` }))
    const progressByTask = new Map<string, Deferred<{ status: string; stages?: { progress: number }[]; error?: string }>>()
    vi.mocked(getTaskProgress).mockImplementation((taskId: string) => {
      const progress = defer<{ status: string; stages?: { progress: number }[]; error?: string }>()
      progressByTask.set(taskId, progress)
      return progress.promise
    })

    routeParams.reportId = 'r1'
    await mountWorkbench()
    await workbench.startAudit()
    routeParams.reportId = 'r2'
    await settle()
    await workbench.startAudit()
    routeParams.reportId = 'r1'
    await settle()

    progressByTask.get('task-r1')!.resolve({ status: 'completed', stages: [{ progress: 1 }] })
    await settle()
    routeParams.reportId = 'r2'
    await settle()

    expect.soft(workbench.auditRunning.value).toBe(true)
    vi.mocked(getReconciliationMatrix).mockClear()
    vi.mocked(getUfaReconciliations).mockClear()

    progressByTask.get('task-r2')!.resolve({ status: 'completed', stages: [{ progress: 1 }] })
    await settle()

    expect(workbench.auditRunning.value).toBe(false)
    expect(getReconciliationMatrix).toHaveBeenCalledWith('r2')
    expect(getUfaReconciliations).toHaveBeenCalledWith('r2', 'current')
    expect(getUfaReconciliations).toHaveBeenCalledWith('r2', 'cross')
  })

  it('未解析报告 getReportContent 返回 409 时保留真实报告元信息，不坠入离线演示模式', async () => {
    vi.mocked(getReportContent).mockRejectedValue(
      Object.assign(new Error('Request failed with status code 409'), {
        response: { status: 409, data: { detail: { code: 'REPORT_NOT_PARSED' } } },
      }),
    )

    routeParams.reportId = 'r1'
    await mountWorkbench()

    const store = useAuditStore()
    expect(workbench.mockMode.value).toBe(false)
    expect(workbench.loadError.value).toBe('')
    expect(loadMockData).not.toHaveBeenCalled()
    expect(store.report?.id).toBe('r1')
    expect(store.issues.map((i) => i.id)).toEqual(['r1-issue'])
  })

  it('getAllIssues 失败时保留已加载真实报告与正文，暴露问题列表错误态供单页重试', async () => {
    vi.mocked(getAllIssues).mockRejectedValue(new Error('问题接口超时'))

    routeParams.reportId = 'r1'
    await mountWorkbench()

    const store = useAuditStore()
    expect(workbench.mockMode.value).toBe(false)
    expect(loadMockData).not.toHaveBeenCalled()
    expect(store.report?.id).toBe('r1')
    expect(store.contentHtml).toContain('r1 正文')
    expect(store.issuesError).toBe('问题接口超时')
  })

  it('auditProgress 按当前 reportId 隔离且 auditOutcome 触发勾稽刷新不受历史 store.error 阻断', async () => {
    const progressByTask = new Map<string, Deferred<{ status: string; stages?: { progress: number }[]; error?: string }>>()
    vi.mocked(triggerAudit).mockImplementation(async (rid: string) => ({
      task_id: `task-${rid}`,
      report_id: rid,
      session_id: `ses-${rid}`,
      status: 'pending',
      created_at: '',
    }))
    vi.mocked(getTaskProgress).mockImplementation((tid: string) => {
      const d = defer<{ status: string; stages?: { progress: number }[]; error?: string }>()
      progressByTask.set(tid, d)
      return d.promise
    })

    routeParams.reportId = 'r1'
    await mountWorkbench()
    const store = useAuditStore()
    await workbench.startAudit()
    progressByTask.get('task-r1')!.resolve({ status: 'running', stages: [{ progress: 0.7 }] })
    await settle()
    expect(workbench.auditProgress.value).toBe(0.7)

    routeParams.reportId = 'r2'
    await settle()
    expect(workbench.auditProgress.value).toBe(0)

    await workbench.startAudit()
    store.error = '历史无关提示错误'
    vi.mocked(getReconciliationMatrix).mockClear()
    progressByTask.get('task-r2')!.resolve({ status: 'completed', stages: [{ progress: 1 }] })
    await settle()
    expect(getReconciliationMatrix).toHaveBeenCalledWith('r2')
  })
})