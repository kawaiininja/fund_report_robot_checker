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

async function settle() {
  await nextTick()
  await new Promise((resolve) => setTimeout(resolve, 10))
  await nextTick()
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

describe('AuditWorkbenchView 审核态按报告作用域表达（真实 store + 真实视图）', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
    clearRoute()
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
  })

  afterEach(() => {
    vi.useRealTimers()
  })

  it('r1 审核在途切到 r3：新报告审核按钮可用，不显示旧报告的进度文案', async () => {
    vi.mocked(triggerAudit).mockResolvedValue({ task_id: 'task-r1' })
    const progress = defer<{ status: string; stages?: { progress: number }[]; error?: string }>()
    vi.mocked(getTaskProgress).mockReturnValue(progress.promise)

    routeParams.reportId = 'r1'
    const wrapper = mount(AuditWorkbenchView)
    await settle()
    await auditButton(wrapper).trigger('click')
    await settle()
    expect(getTaskProgress).toHaveBeenCalledWith('task-r1')

    await conclusionButton(wrapper).trigger('click')
    progress.resolve({ status: 'running', stages: [{ progress: 0.6 }, { progress: 0.6 }] })
    await settle()
    expect(wrapper.text()).toContain('正在审核中... (60%)')

    routeParams.reportId = 'r3'
    await settle()
    const store = useAuditStore()
    expect(store.report?.id).toBe('r3')

    const btn = auditButton(wrapper)
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toBe('🤖 让审文审核')
    expect(wrapper.text()).not.toContain('正在审核中')
    expect(wrapper.text()).not.toContain('(60%)')
    expect(store.auditRunning).toBe(true)
    expect(store.auditReportId).toBe('r1')
  })

  it('r1 审核在途切到 r3 后旧轮询 failed：r3 不被旧失败态污染，审核按钮仍可用', async () => {
    vi.mocked(triggerAudit).mockResolvedValue({ task_id: 'task-r1' })
    const progress = defer<{ status: string; stages?: { progress: number }[]; error?: string }>()
    vi.mocked(getTaskProgress).mockReturnValue(progress.promise)

    routeParams.reportId = 'r1'
    const wrapper = mount(AuditWorkbenchView)
    await settle()
    await auditButton(wrapper).trigger('click')
    await settle()

    routeParams.reportId = 'r3'
    await settle()
    const store = useAuditStore()
    expect(store.report?.id).toBe('r3')

    progress.resolve({ status: 'failed', error: 'r1 审核失败', stages: [{ progress: 1 }] })
    await settle()
    await conclusionButton(wrapper).trigger('click')
    await nextTick()

    const btn = auditButton(wrapper)
    expect(btn.attributes('disabled')).toBeUndefined()
    expect(btn.text()).toBe('🤖 让审文审核')
    expect(wrapper.text()).not.toContain('正在审核中')
    expect(wrapper.text()).not.toContain('r1 审核失败')
    expect(store.error).toBeNull()
    expect(store.report?.id).toBe('r3')
    expect(store.auditRunning).toBe(true)
    expect(store.auditReportId).toBe('r1')
  })

  it('停留 r1：审核中按钮禁用、进度推进，完成后自动重载 r1（回归守护）', async () => {
    vi.useFakeTimers()
    vi.mocked(triggerAudit).mockResolvedValue({ task_id: 'task-r1' })
    vi.mocked(getTaskProgress)
      .mockResolvedValueOnce({ status: 'running', stages: [{ progress: 0.6 }, { progress: 0.6 }] })
      .mockResolvedValueOnce({ status: 'completed', stages: [{ progress: 1 }, { progress: 1 }] })

    routeParams.reportId = 'r1'
    const wrapper = mount(AuditWorkbenchView)
    await settleFake()
    await auditButton(wrapper).trigger('click')
    await settleFake()

    expect(auditButton(wrapper).attributes('disabled')).toBeDefined()
    expect(auditButton(wrapper).text()).toBe('审核中...')
    await conclusionButton(wrapper).trigger('click')
    await nextTick()
    expect(wrapper.text()).toContain('正在审核中... (60%)')

    vi.mocked(getReportContent).mockImplementation(async (rid: string) =>
      contentPayload(rid, `<div data-node-id="${rid}-sec1">${rid} 审核后正文</div>`),
    )
    vi.mocked(getReport).mockClear()
    vi.mocked(getReportContent).mockClear()
    vi.mocked(getAllIssues).mockClear()

    await vi.advanceTimersByTimeAsync(3000)
    await settleFake()

    expect(vi.mocked(getReport).mock.calls.map(([rid]) => rid)).toContain('r1')
    expect(vi.mocked(getReportContent).mock.calls.map(([rid]) => rid)).toContain('r1')
    expect(vi.mocked(getAllIssues).mock.calls.map(([rid]) => rid)).toContain('r1')
    const store = useAuditStore()
    expect(store.report?.id).toBe('r1')
    expect(store.contentHtml).toContain('r1 审核后正文')
    expect(store.auditRunning).toBe(false)
    expect(auditButton(wrapper).attributes('disabled')).toBeUndefined()
    expect(auditButton(wrapper).text()).toBe('🤖 让审文审核')
    expect(wrapper.text()).not.toContain('正在审核中')
  })
})
