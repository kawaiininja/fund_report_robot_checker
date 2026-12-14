import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { nextTick, reactive } from 'vue'
import { mount, config, enableAutoUnmount, type VueWrapper } from '@vue/test-utils'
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

import AuditWorkbenchView from '../../AuditWorkbenchView.vue'
import { useAuditStore } from '@/stores/audit'
import {
  getAllIssues,
  getCurrentAuditingReport,
  getCrossPeriod,
  getReconciliationMatrix,
  getReport,
  getReportContent,
  getTaskProgress,
  getUfaFields,
  getUfaReconciliations,
  getUfaSummary,
  triggerAudit,
} from '@/api/report'

interface Deferred<T> {
  promise: Promise<T>
  resolve: (value: T) => void
}

function defer<T>(): Deferred<T> {
  let resolve!: (value: T) => void
  const promise = new Promise<T>((res) => { resolve = res })
  return { promise, resolve }
}

interface ProgressPayload {
  status: string
  stages?: { progress: number }[]
  error?: string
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

function contentPayload(rid: string, html?: string): ReportContent {
  return {
    reportId: rid,
    sectionId: null,
    contentHtml: html ?? `<div data-node-id="${rid}-sec1">${rid} 正文</div>`,
    totalSections: 1,
    totalChars: 100,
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

async function settleFake() {
  await nextTick()
  await vi.advanceTimersByTimeAsync(20)
  await nextTick()
}

function clearRoute() {
  Object.keys(routeQuery).forEach((k) => { delete routeQuery[k] })
  Object.keys(routeParams).forEach((k) => { delete routeParams[k] })
}

function auditButton(wrapper: VueWrapper) {
  const btn = wrapper
    .findAll('button')
    .find((b) => b.text() === '🤖 让审文审核' || b.text() === '审核中...')
  if (!btn) throw new Error('audit button not found')
  return btn
}

function conclusionButton(wrapper: VueWrapper) {
  const btn = wrapper.findAll('button').find((b) => b.text() === '审核结论')
  if (!btn) throw new Error('conclusion button not found')
  return btn
}

/** 每次轮询请求各自挂起，由用例显式决定何时返回何种状态 */
function queueProgress(): Deferred<ProgressPayload>[] {
  const calls: Deferred<ProgressPayload>[] = []
  vi.mocked(getTaskProgress).mockImplementation(() => {
    const d = defer<ProgressPayload>()
    calls.push(d)
    return d.promise
  })
  return calls
}

function resolveLatest(calls: Deferred<ProgressPayload>[], payload: ProgressPayload) {
  calls[calls.length - 1].resolve(payload)
}

function mockAuditedPayloads() {
  vi.mocked(getReportContent).mockImplementation(async (rid: string) =>
    contentPayload(rid, `<div data-node-id="${rid}-sec1">${rid} 审核后正文</div>`),
  )
  vi.mocked(getAllIssues).mockImplementation(async (rid: string) => ({
    total: 1,
    page: 1,
    pageSize: 100,
    items: [{ ...issuePayload(rid), id: `${rid}-new-issue` }],
  }))
}

function clearLoadCalls() {
  vi.mocked(getReport).mockClear()
  vi.mocked(getReportContent).mockClear()
  vi.mocked(getAllIssues).mockClear()
}

function loadedRids(mockFn: (...args: any[]) => any) {
  return vi.mocked(mockFn).mock.calls.map(([rid]) => rid)
}

describe('AuditWorkbenchView 切回原报告后反映该报告自己的审核结局', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
    clearRoute()
    vi.useFakeTimers()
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
      fields: [],
    }))
    vi.mocked(getUfaReconciliations).mockImplementation(
      async (rid: string, scope?: UfaReconciliationScope) => ufaResponse(rid, scope ?? 'current'),
    )
    vi.mocked(getCurrentAuditingReport).mockResolvedValue({
      reportId: null,
      inProgressCount: 0,
      pendingReviewCount: 0,
    })
    vi.mocked(triggerAudit).mockResolvedValue({ task_id: 'task-r1' })
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('r1 审核在 r3 期间 completed：切回 r1 后按钮可用、无冻结进度，数据已刷新', async () => {
    const calls = queueProgress()
    routeParams.reportId = 'r1'
    const wrapper = mount(AuditWorkbenchView)
    await settleFake()
    await auditButton(wrapper).trigger('click')
    await settleFake()
    expect(getTaskProgress).toHaveBeenCalledWith('task-r1')
    expect(calls).toHaveLength(1)

    calls[0].resolve({ status: 'running', stages: [{ progress: 0.4 }, { progress: 0.4 }] })
    await settleFake()
    await conclusionButton(wrapper).trigger('click')
    await nextTick()
    expect(wrapper.text()).toContain('正在审核中... (40%)')
    expect(auditButton(wrapper).attributes('disabled')).toBeDefined()

    routeParams.reportId = 'r3'
    await settleFake()
    const store = useAuditStore()
    expect(store.report?.id).toBe('r3')
    expect(auditButton(wrapper).attributes('disabled')).toBeUndefined()
    clearLoadCalls()

    await vi.advanceTimersByTimeAsync(3000)
    resolveLatest(calls, { status: 'completed', stages: [{ progress: 1 }, { progress: 1 }] })
    await settleFake()

    expect(store.auditRunning).toBe(true)
    expect(store.auditReportId).toBe('r1')
    expect(store.error).toBeNull()
    expect(store.report?.id).toBe('r3')
    expect(wrapper.text()).not.toContain('正在审核中')
    expect(loadedRids(getReport)).not.toContain('r1')
    expect(loadedRids(getReportContent)).not.toContain('r1')
    expect(loadedRids(getAllIssues)).not.toContain('r1')

    mockAuditedPayloads()
    routeParams.reportId = 'r1'
    await settleFake()

    expect(store.report?.id).toBe('r1')
    expect(store.contentHtml).toContain('r1 审核后正文')
    expect(store.issues.map((i) => i.id)).toEqual(['r1-new-issue'])
    const btn = auditButton(wrapper)
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toBe('🤖 让审文审核')
    expect(wrapper.text()).not.toContain('审核中...')
    expect(wrapper.text()).not.toContain('正在审核中')
    expect(wrapper.text()).not.toContain('(40%)')
  })

  it('r1 审核在 r3 期间 failed：切回 r1 后不卡在审核中，失败态对 r1 可见且未污染 r3', async () => {
    const calls = queueProgress()
    routeParams.reportId = 'r1'
    const wrapper = mount(AuditWorkbenchView)
    await settleFake()
    await auditButton(wrapper).trigger('click')
    await settleFake()

    calls[0].resolve({ status: 'running', stages: [{ progress: 0.4 }, { progress: 0.4 }] })
    await settleFake()
    await conclusionButton(wrapper).trigger('click')
    await nextTick()
    expect(wrapper.text()).toContain('正在审核中... (40%)')

    routeParams.reportId = 'r3'
    await settleFake()
    const store = useAuditStore()
    expect(store.report?.id).toBe('r3')
    clearLoadCalls()

    await vi.advanceTimersByTimeAsync(3000)
    resolveLatest(calls, { status: 'failed', error: 'r1 审核失败', stages: [{ progress: 1 }] })
    await settleFake()

    expect(store.error).toBeNull()
    expect(store.auditRunning).toBe(true)
    expect(store.auditReportId).toBe('r1')
    expect(store.report?.id).toBe('r3')
    expect(store.contentHtml).toContain('r3 正文')
    expect(auditButton(wrapper).attributes('disabled')).toBeUndefined()
    expect(wrapper.text()).not.toContain('正在审核中')
    expect(wrapper.text()).not.toContain('r1 审核失败')
    expect(loadedRids(getReport)).not.toContain('r1')
    expect(loadedRids(getReportContent)).not.toContain('r1')
    expect(loadedRids(getAllIssues)).not.toContain('r1')

    routeParams.reportId = 'r1'
    await settleFake()

    expect(store.report?.id).toBe('r1')
    expect(store.error).toBeNull()
    const btn = auditButton(wrapper)
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toBe('🤖 让审文审核')
    expect(wrapper.text()).not.toContain('审核中...')
    expect(wrapper.text()).not.toContain('正在审核中')
    expect(wrapper.text()).not.toContain('(40%)')
    expect(wrapper.text()).toContain('r1 审核失败')
  })

  it('切回仍在审核中的 r1：进度恢复推进、按钮禁用，完成后自动重载 r1', async () => {
    const calls = queueProgress()
    routeParams.reportId = 'r1'
    const wrapper = mount(AuditWorkbenchView)
    await settleFake()
    await auditButton(wrapper).trigger('click')
    await settleFake()

    calls[0].resolve({ status: 'running', stages: [{ progress: 0.4 }, { progress: 0.4 }] })
    await settleFake()
    await conclusionButton(wrapper).trigger('click')
    await nextTick()
    expect(wrapper.text()).toContain('正在审核中... (40%)')

    routeParams.reportId = 'r3'
    await settleFake()
    const store = useAuditStore()
    expect(store.report?.id).toBe('r3')
    expect(auditButton(wrapper).attributes('disabled')).toBeUndefined()

    await vi.advanceTimersByTimeAsync(3000)
    expect(store.report?.id).toBe('r3')
    expect(store.auditRunning).toBe(true)

    routeParams.reportId = 'r1'
    await settleFake()
    expect(store.report?.id).toBe('r1')
    expect(auditButton(wrapper).attributes('disabled')).toBeDefined()
    expect(auditButton(wrapper).text()).toBe('审核中...')

    resolveLatest(calls, { status: 'running', stages: [{ progress: 0.7 }, { progress: 0.7 }] })
    await settleFake()
    expect(wrapper.text()).toContain('正在审核中... (70%)')
    expect(auditButton(wrapper).attributes('disabled')).toBeDefined()

    mockAuditedPayloads()
    await vi.advanceTimersByTimeAsync(3000)
    clearLoadCalls()
    resolveLatest(calls, { status: 'completed', stages: [{ progress: 1 }, { progress: 1 }] })
    await settleFake()

    expect(loadedRids(getReport)).toContain('r1')
    expect(loadedRids(getReportContent)).toContain('r1')
    expect(loadedRids(getAllIssues)).toContain('r1')
    expect(store.report?.id).toBe('r1')
    expect(store.contentHtml).toContain('r1 审核后正文')
    expect(store.issues.map((i) => i.id)).toEqual(['r1-new-issue'])
    expect(store.auditRunning).toBe(false)
    expect(auditButton(wrapper).attributes('disabled')).toBeUndefined()
    expect(auditButton(wrapper).text()).toBe('🤖 让审文审核')
    expect(wrapper.text()).not.toContain('正在审核中')
  })

  it('停留 r1：审核中按钮禁用、进度推进，完成后自动重载 r1（回归守护）', async () => {
    const calls = queueProgress()
    routeParams.reportId = 'r1'
    const wrapper = mount(AuditWorkbenchView)
    await settleFake()
    await auditButton(wrapper).trigger('click')
    await settleFake()

    calls[0].resolve({ status: 'running', stages: [{ progress: 0.6 }, { progress: 0.6 }] })
    await settleFake()
    expect(auditButton(wrapper).attributes('disabled')).toBeDefined()
    expect(auditButton(wrapper).text()).toBe('审核中...')
    await conclusionButton(wrapper).trigger('click')
    await nextTick()
    expect(wrapper.text()).toContain('正在审核中... (60%)')

    mockAuditedPayloads()
    await vi.advanceTimersByTimeAsync(3000)
    clearLoadCalls()
    resolveLatest(calls, { status: 'completed', stages: [{ progress: 1 }, { progress: 1 }] })
    await settleFake()

    expect(loadedRids(getReport)).toContain('r1')
    expect(loadedRids(getReportContent)).toContain('r1')
    expect(loadedRids(getAllIssues)).toContain('r1')
    const store = useAuditStore()
    expect(store.report?.id).toBe('r1')
    expect(store.contentHtml).toContain('r1 审核后正文')
    expect(store.auditRunning).toBe(false)
    expect(auditButton(wrapper).attributes('disabled')).toBeUndefined()
    expect(auditButton(wrapper).text()).toBe('🤖 让审文审核')
    expect(wrapper.text()).not.toContain('正在审核中')
  })
})