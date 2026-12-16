import { describe, it, expect, vi, beforeEach } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

vi.mock('@/api/report', () => ({
  getReport: vi.fn(),
  getReportContent: vi.fn(),
  getAllIssues: vi.fn(),
  getIssues: vi.fn(),
  triggerAudit: vi.fn(),
  getTaskProgress: vi.fn(),
  getUfaSummary: vi.fn(),
  getUfaReconciliations: vi.fn(),
  listReports: vi.fn().mockResolvedValue({ total: 0, page: 1, pageSize: 1, items: [] }),
}))

vi.mock('@/api/issue', () => ({
  updateIssueStatus: vi.fn(),
}))

vi.mock('@/api/robot', () => ({
  sendRobotMessage: vi.fn(),
  getChatHistory: vi.fn().mockResolvedValue({ messages: [] }),
  getChatSessions: vi.fn().mockResolvedValue({ sessions: [] }),
  deleteChatSession: vi.fn(),
}))

vi.mock('@/api/analytics', () => ({
  getSummary: vi.fn(),
}))

vi.mock('@/api/scanner', () => ({
  getScannerStatus: vi.fn().mockResolvedValue({ running: false }),
}))

vi.mock('@/router', () => ({
  default: {
    currentRoute: {
      value: {
        path: '/audit',
        query: { reportId: 'r-from-route' },
        params: {},
      },
    },
  },
}))

import { useAuditStore } from '@/stores/audit'
import { getAllIssues, getReport, getReportContent, getUfaSummary } from '@/api/report'
import { triggerAudit, getTaskProgress } from '@/api/report'
import { sendRobotMessage } from '@/api/robot'
import type { Issue, Report } from '@/api/report'
import { EXTRACT_LOG_PROMPT } from '@/views/audit-workbench/formatExtractLog'

function makeIssue(id: string): Issue {
  return {
    id,
    reportId: 'r1',
    severity: 'warning',
    section: 's',
    sectionTitle: 's',
    title: 't',
    description: 'd',
    ruleId: null,
    highlightPos: null,
    status: 'pending',
    handler: null,
    handledAt: null,
    createdAt: null,
  }
}

function makeReport(id: string): Report {
  return {
    id,
    fund: null,
    reportType: '季报',
    periodEnd: '2026-03-31',
    status: '待审核',
    version: '1',
    fileUrl: null,
    documentTree: [{ id: `${id}-sec`, title: '章节', level: 1, pageNumber: 1, children: [] }],
    issueSummary: { danger: 0, warning: 0, info: 0, skip: 0 },
    handler: null,
    createdAt: null,
    auditVerdict: null,
  }
}

describe('useAuditStore – loadIssues', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
  })

  it('calls getAllIssues and writes issues + total to store', async () => {
    vi.mocked(getAllIssues).mockResolvedValueOnce({
      total: 2,
      page: 1,
      pageSize: 100,
      items: [makeIssue('i1'), makeIssue('i2')],
    })

    const store = useAuditStore()
    await store.loadIssues('r1')

    expect(getAllIssues).toHaveBeenCalledWith('r1', {})
    expect(store.issues).toHaveLength(2)
    expect(store.issuesTotal).toBe(2)
    expect(store.error).toBeNull()
  })

  it('passes filters through to getAllIssues', async () => {
    vi.mocked(getAllIssues).mockResolvedValueOnce({
      total: 0,
      page: 1,
      pageSize: 100,
      items: [],
    })

    const store = useAuditStore()
    await store.loadIssues('r1', { severity: 'danger' })

    expect(getAllIssues).toHaveBeenCalledWith('r1', { severity: 'danger' })
  })

  it('on error: sets readable error message, store remains usable', async () => {
    vi.mocked(getAllIssues).mockRejectedValueOnce(new Error('网络错误'))

    const store = useAuditStore()
    await store.loadIssues('r1')

    expect(store.error).toBe('网络错误')
    expect(store.issuesError).toBe('网络错误')
  })

  it('clears an old error when a retry succeeds', async () => {
    vi.mocked(getAllIssues)
      .mockRejectedValueOnce(new Error('首次加载失败'))
      .mockResolvedValueOnce({
        total: 1,
        page: 1,
        pageSize: 100,
        items: [makeIssue('i1')],
      })

    const store = useAuditStore()
    await store.loadIssues('r1')
    expect(store.error).toBe('首次加载失败')
    expect(store.issuesError).toBe('首次加载失败')

    await store.loadIssues('r1')
    expect(store.error).toBeNull()
    expect(store.issuesError).toBeNull()
    expect(store.issues.map((issue) => issue.id)).toEqual(['i1'])
  })

  it('preserves a same-text error owned by another action when issues retry succeeds', async () => {
    vi.mocked(getAllIssues)
      .mockRejectedValueOnce(new Error('相同错误'))
      .mockResolvedValueOnce({ total: 0, page: 1, pageSize: 100, items: [] })
    vi.mocked(getReportContent).mockRejectedValueOnce(new Error('相同错误'))

    const store = useAuditStore()
    await store.loadIssues('r1')
    await store.loadContent('r1')
    await store.loadIssues('r1')

    expect(store.issuesError).toBeNull()
    expect(store.error).toBe('相同错误')
  })

  it('clearError clears both shared and issues errors', async () => {
    vi.mocked(getAllIssues).mockRejectedValueOnce(new Error('问题加载失败'))

    const store = useAuditStore()
    await store.loadIssues('r1')
    store.clearError()

    expect(store.error).toBeNull()
    expect(store.issuesError).toBeNull()
  })
})

describe('useAuditStore – 加载成败与迟到响应令牌', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
  })

  it('loadReport/loadContent/loadIssues 向调用方表达成败', async () => {
    vi.mocked(getReport).mockRejectedValueOnce(Object.assign(new Error('not found'), { response: { status: 404 } }))
    vi.mocked(getReportContent).mockRejectedValueOnce(new Error('加载正文失败'))
    vi.mocked(getAllIssues).mockRejectedValueOnce(new Error('加载问题列表失败'))

    const store = useAuditStore()
    const reportOutcome = await store.loadReport('r1')
    const contentOutcome = await store.loadContent('r1')
    const issuesOutcome = await store.loadIssues('r1')

    expect(reportOutcome).toMatchObject({ ok: false })
    expect((reportOutcome as { error?: any }).error?.response?.status).toBe(404)
    expect(contentOutcome).toMatchObject({ ok: false })
    expect(issuesOutcome).toMatchObject({ ok: false })
    expect(store.error).toBe('加载问题列表失败')
    expect(store.issuesError).toBe('加载问题列表失败')
  })

  it('成功加载返回 ok:true', async () => {
    vi.mocked(getReportContent).mockResolvedValueOnce({
      reportId: 'r1',
      sectionId: null,
      contentHtml: '<p>正文</p>',
      totalSections: 1,
      totalChars: 2,
    })
    const store = useAuditStore()
    await expect(store.loadContent('r1')).resolves.toMatchObject({ ok: true })
    expect(store.contentHtml).toBe('<p>正文</p>')
  })

  it('新报告接管后，旧报告的迟到正文不写共享状态，也不复位 loading', async () => {
    let releaseOldContent: (value: any) => void = () => {}
    vi.mocked(getReportContent).mockImplementationOnce(
      () => new Promise((resolve) => { releaseOldContent = resolve }),
    )
    vi.mocked(getReport).mockResolvedValueOnce(makeReport('r-new'))

    const store = useAuditStore()
    const pending = store.loadContent('r-old')
    store.contentHtml = '<p>新报告正文</p>'
    store.contentTotalChars = 300
    store.contentTotalSections = 3
    await store.loadReport('r-new')
    store.loading = true

    releaseOldContent({
      reportId: 'r-old',
      sectionId: null,
      contentHtml: '<p>旧报告正文</p>',
      totalSections: 9,
      totalChars: 900,
    })
    await pending

    expect(store.contentHtml).toBe('<p>新报告正文</p>')
    expect(store.contentTotalChars).toBe(300)
    expect(store.contentTotalSections).toBe(3)
    expect(store.loading).toBe(true)
  })

  it('新报告接管后，旧报告的迟到报告元数据与问题列表都不写共享状态', async () => {
    let releaseOldReport: (value: any) => void = () => {}
    let releaseOldIssues: (value: any) => void = () => {}
    vi.mocked(getReport)
      .mockImplementationOnce(() => new Promise((resolve) => { releaseOldReport = resolve }))
      .mockResolvedValueOnce(makeReport('r-new'))
    vi.mocked(getAllIssues).mockImplementationOnce(
      () => new Promise((resolve) => { releaseOldIssues = resolve }),
    )

    const store = useAuditStore()
    const pendingReport = store.loadReport('r-old')
    const pendingIssues = store.loadIssues('r-old')
    await store.loadReport('r-new')
    store.issues = [makeIssue('new-issue')]
    store.issuesTotal = 1

    releaseOldReport(makeReport('r-old'))
    releaseOldIssues({ total: 1, page: 1, pageSize: 100, items: [makeIssue('old-issue')] })
    await Promise.all([pendingReport, pendingIssues])

    expect(store.report?.id).toBe('r-new')
    expect(store.issues.map((i) => i.id)).toEqual(['new-issue'])
    expect(store.issuesTotal).toBe(1)
    expect(store.error).toBeNull()
  })

  it('同一报告被更新的一次加载取代后，旧加载的迟到正文不写回', async () => {
    let releaseFirst: (value: any) => void = () => {}
    vi.mocked(getReportContent)
      .mockImplementationOnce(() => new Promise((resolve) => { releaseFirst = resolve }))
      .mockResolvedValueOnce({
        reportId: 'r1',
        sectionId: null,
        contentHtml: '<p>第二次正文</p>',
        totalSections: 2,
        totalChars: 20,
      })
    vi.mocked(getReport).mockResolvedValue(makeReport('r1'))

    const store = useAuditStore()
    await store.loadReport('r1')
    const first = store.loadContent('r1')
    await store.loadReport('r1')
    await store.loadContent('r1')
    releaseFirst({
      reportId: 'r1',
      sectionId: null,
      contentHtml: '<p>第一次正文</p>',
      totalSections: 1,
      totalChars: 10,
    })
    await first

    expect(store.contentHtml).toBe('<p>第二次正文</p>')
    expect(store.contentTotalChars).toBe(20)
  })
})

describe('useAuditStore – robotPanelIssueId（问题排查）', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
  })

  it('sendRobotChat 透传 issue_id 给 sendRobotMessage', async () => {
    const { sendRobotMessage } = await import('@/api/robot')
    vi.mocked(sendRobotMessage).mockResolvedValueOnce(undefined)
    const store = useAuditStore()
    store.setRobotPanelIssueId('issue-1', '净值披露不一致')
    await store.sendRobotChat('排查一下这个问题：净值披露不一致')
    expect(sendRobotMessage).toHaveBeenCalledWith(
      null, null,
      '排查一下这个问题：净值披露不一致',
      expect.any(Function),
      expect.any(Object),
      null,
      'issue-1',
    )
  })

  it('默认 issueId 为 null', async () => {
    const { sendRobotMessage } = await import('@/api/robot')
    vi.mocked(sendRobotMessage).mockResolvedValueOnce(undefined)
    const store = useAuditStore()
    await store.sendRobotChat('普通问题')
    expect(sendRobotMessage).toHaveBeenCalledWith(
      null, null, '普通问题',
      expect.any(Function), expect.any(Object), null, null,
    )
  })

  it('setRobotPanelIssueId(null) 清除绑定与标题', () => {
    const store = useAuditStore()
    store.setRobotPanelIssueId('issue-1', '净值披露不一致')
    store.setRobotPanelIssueId(null)
    expect(store.robotPanelIssueId).toBeNull()
    expect(store.robotPanelIssueTitle).toBeNull()
  })
})

describe('useAuditStore – 查看报告提取日志', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
  })

  it('无打开报告时提示先打开工作台，且不调 SSE', async () => {
    const { default: router } = await import('@/router')
    router.currentRoute.value = {
      path: '/reports',
      query: {},
      params: {},
    } as any

    const store = useAuditStore()
    await store.sendRobotChat(EXTRACT_LOG_PROMPT)
    expect(getUfaSummary).not.toHaveBeenCalled()
    expect(getReport).not.toHaveBeenCalled()
    expect(sendRobotMessage).not.toHaveBeenCalled()
    expect(store.robotMessages[0]).toEqual({
      role: 'user',
      content: EXTRACT_LOG_PROMPT,
    })
    expect(store.robotMessages[1].role).toBe('assistant')
    expect(store.robotMessages[1].content).toContain('审核工作台')
  })

  it('按工作台路由 reportId 拉取该报告的提取日志，不使用 store 里的旧报告', async () => {
    const { default: router } = await import('@/router')
    router.currentRoute.value = {
      path: '/audit',
      query: { reportId: 'r-from-route' },
      params: {},
    } as any

    vi.mocked(getReport).mockResolvedValueOnce({
      id: 'r-from-route',
      fund: {
        id: 'f1',
        code: '000312',
        name: '路由基金',
        type: null,
        manager: null,
      },
      reportType: '季报',
      periodEnd: '2025-03-31',
      status: '待审核',
      version: '1',
      fileUrl: null,
      documentTree: [],
      issueSummary: { danger: 0, warning: 0, info: 0, skip: 0 },
      handler: null,
      createdAt: null,
      auditVerdict: null,
    } as Report)
    vi.mocked(getUfaSummary).mockResolvedValueOnce({
      available: true,
      channelUSupported: true,
      fieldsPersisted: 10,
      rulesPassed: 8,
      rulesPassedCurrent: 5,
      rulesPassedCross: 3,
      rulesFailed: 1,
      rulesSkipped: 1,
      extractionEngine: 'fund_extractor',
      passedChapterDistribution: [
        {
          chapter: '3.1',
          label: '3.1 主要会计数据和财务指标',
          count: 5,
        },
        {
          chapter: '7.4',
          label: '7.4 净资产变动表',
          count: 3,
        },
      ],
    })

    const store = useAuditStore()
    // store 里残留另一份报告，不应被采用
    store.report = {
      id: 'r-stale',
      fund: {
        id: 'f0',
        code: '999999',
        name: '过期基金',
        type: null,
        manager: null,
      },
      reportType: '年报',
      periodEnd: '2024-12-31',
      status: '待审核',
      version: '1',
      fileUrl: null,
      documentTree: [],
      issueSummary: { danger: 0, warning: 0, info: 0, skip: 0 },
      handler: null,
      createdAt: null,
      auditVerdict: null,
    } as Report

    await store.sendRobotChat(EXTRACT_LOG_PROMPT)

    expect(getReport).toHaveBeenCalledWith('r-from-route')
    expect(getUfaSummary).toHaveBeenCalledWith('r-from-route')
    expect(sendRobotMessage).not.toHaveBeenCalled()
    const reply = store.robotMessages[1].content
    expect(reply).toContain('000312 路由基金')
    expect(reply).not.toContain('过期基金')
    expect(reply).toContain('- 通过：8（当期比对 5 · 跨期比对 3）')
    expect(reply).toContain('通过项章节分布')
    expect(reply).toContain('3.1 主要会计数据和财务指标')
    expect(reply).toContain('7.4 净资产变动表')
  })

  it('摘要无章节分布时用明细接口兜底聚合', async () => {
    const { default: router } = await import('@/router')
    const { getUfaReconciliations } = await import('@/api/report')
    router.currentRoute.value = {
      path: '/audit',
      query: { reportId: 'r-fallback' },
      params: {},
    } as any

    vi.mocked(getReport).mockResolvedValueOnce({
      id: 'r-fallback',
      fund: {
        id: 'f1',
        code: '000216',
        name: '兜底基金',
        type: null,
        manager: null,
      },
      reportType: '季报',
      periodEnd: '2025-12-31',
      status: '待审核',
      version: '1',
      fileUrl: null,
      documentTree: [],
      issueSummary: { danger: 0, warning: 0, info: 0, skip: 0 },
      handler: null,
      createdAt: null,
      auditVerdict: null,
    } as Report)
    vi.mocked(getUfaSummary).mockResolvedValueOnce({
      available: true,
      channelUSupported: true,
      fieldsPersisted: 10,
      rulesPassed: 2,
      rulesPassedCurrent: 1,
      rulesPassedCross: 1,
      rulesFailed: 0,
      rulesSkipped: 0,
      passedChapterDistribution: [],
    })
    vi.mocked(getUfaReconciliations).mockImplementation(async (_id, scope) => ({
      reportId: 'r-fallback',
      runId: 'run-1',
      scope: scope || 'current',
      results: [
        {
          id: '1',
          ruleCode: 'UFA-1',
          ruleName: '当期勾稽',
          formula: '四季报_3.1 主要财务指标_A_本期=四季报_3.1 主要财务指标_A_上期',
          status: 'pass',
          severity: 'info',
          leftValue: null,
          rightValue: null,
          diffValue: null,
          message: null,
          missingFields: [],
          placeholderFields: [],
          valueOrigin: '',
          leftItems: [],
        },
      ],
    }))

    const store = useAuditStore()
    await store.sendRobotChat(EXTRACT_LOG_PROMPT)
    const reply = store.robotMessages[1].content
    expect(getUfaReconciliations).toHaveBeenCalled()
    expect(reply).toContain('通过项章节分布')
    expect(reply).toContain('3.1 主要财务指标')
  })
})

describe('useAuditStore – 审核轮询完成重载绑定当前报告', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
  })

  function deferProgress() {
    let resolve!: (value: any) => void
    const promise = new Promise<any>((res) => { resolve = res })
    return { promise, resolve }
  }

  async function flushMicrotasks() {
    await new Promise((resolve) => setTimeout(resolve, 0))
  }

  function contentPayload(rid: string, html = `<p>${rid} 正文</p>`) {
    return { reportId: rid, sectionId: null, contentHtml: html, totalSections: 1, totalChars: 10 }
  }

  function issuesPayload(rid: string, issueId = `${rid}-issue`) {
    return { total: 1, page: 1, pageSize: 100, items: [{ ...makeIssue(issueId), reportId: rid }] }
  }

  async function arrangeAuditOnR1() {
    vi.mocked(getReport).mockImplementation(async (rid: string) => makeReport(rid))
    vi.mocked(getReportContent).mockImplementation(async (rid: string) => contentPayload(rid))
    vi.mocked(getAllIssues).mockImplementation(async (rid: string) => issuesPayload(rid))
    vi.mocked(triggerAudit).mockResolvedValue({ task_id: 'task-r1' })
    const progress = deferProgress()
    vi.mocked(getTaskProgress).mockReturnValue(progress.promise)

    const store = useAuditStore()
    await store.loadReport('r1')
    await store.loadContent('r1')
    await store.loadIssues('r1')
    await store.startAudit('r1')
    return { store, progress }
  }

  async function openR3Fully(store: ReturnType<typeof useAuditStore>) {
    await store.loadReport('r3')
    await store.loadContent('r3')
    await store.loadIssues('r3')
  }

  it('r1 轮询 completed 时已切到 r3：不得以 r1 重载，store 保持 r3', async () => {
    const { store, progress } = await arrangeAuditOnR1()
    await openR3Fully(store)
    vi.mocked(getReport).mockClear()
    vi.mocked(getReportContent).mockClear()
    vi.mocked(getAllIssues).mockClear()

    progress.resolve({ status: 'completed', stages: [{ progress: 100 }, { progress: 100 }] })
    await flushMicrotasks()

    expect(store.report?.id).toBe('r3')
    expect(store.documentTree.map((n) => n.id)).toEqual(['r3-sec'])
    expect(store.contentHtml).toBe('<p>r3 正文</p>')
    expect(store.issues.map((i) => i.id)).toEqual(['r3-issue'])
    expect(vi.mocked(getReport).mock.calls.map(([rid]) => rid)).not.toContain('r1')
    expect(vi.mocked(getReportContent).mock.calls.map(([rid]) => rid)).not.toContain('r1')
    expect(vi.mocked(getAllIssues).mock.calls.map(([rid]) => rid)).not.toContain('r1')
    expect(store.auditProgress).toBe(0)
    expect(store.auditRunning).toBe(true)
    expect(store.error).toBeNull()
  })

  it('r1 轮询 failed 时已切到 r3：不污染 r3 的 error/auditRunning/auditProgress', async () => {
    const { store, progress } = await arrangeAuditOnR1()
    await openR3Fully(store)

    progress.resolve({ status: 'failed', error: 'r1 审核失败', stages: [{ progress: 100 }] })
    await flushMicrotasks()

    expect(store.error).toBeNull()
    expect(store.auditRunning).toBe(true)
    expect(store.auditProgress).toBe(0)
    expect(store.report?.id).toBe('r3')
    expect(store.contentHtml).toBe('<p>r3 正文</p>')
  })

  it('停留在 r1：审核完成后仍自动重载 r1 的 report/issues/content', async () => {
    const { store, progress } = await arrangeAuditOnR1()
    vi.mocked(getReportContent).mockImplementation(async (rid: string) => contentPayload(rid, '<p>r1 审核后正文</p>'))
    vi.mocked(getAllIssues).mockImplementation(async (rid: string) => issuesPayload(rid, 'r1-new-issue'))
    vi.mocked(getReport).mockClear()
    vi.mocked(getReportContent).mockClear()
    vi.mocked(getAllIssues).mockClear()

    progress.resolve({ status: 'completed', stages: [{ progress: 100 }, { progress: 100 }] })
    await flushMicrotasks()

    expect(vi.mocked(getReport).mock.calls.map(([rid]) => rid)).toContain('r1')
    expect(vi.mocked(getReportContent).mock.calls.map(([rid]) => rid)).toContain('r1')
    expect(vi.mocked(getAllIssues).mock.calls.map(([rid]) => rid)).toContain('r1')
    expect(store.report?.id).toBe('r1')
    expect(store.contentHtml).toBe('<p>r1 审核后正文</p>')
    expect(store.issues.map((i) => i.id)).toEqual(['r1-new-issue'])
    expect(store.auditRunning).toBe(false)
    expect(store.auditProgress).toBe(100)
    expect(store.error).toBeNull()
  })

  it('r3 加载在途时 r1 轮询完成：不得把 r3 的在途加载判为 superseded', async () => {
    const { store, progress } = await arrangeAuditOnR1()
    let releaseR3!: (value: Report) => void
    vi.mocked(getReport).mockImplementation((rid: string) =>
      rid === 'r3'
        ? new Promise<Report>((resolve) => { releaseR3 = resolve })
        : Promise.resolve(makeReport(rid)),
    )
    const pendingR3 = store.loadReport('r3')

    progress.resolve({ status: 'completed', stages: [{ progress: 100 }] })
    await flushMicrotasks()

    releaseR3(makeReport('r3'))
    await pendingR3
    await store.loadContent('r3')
    await store.loadIssues('r3')

    expect(store.report?.id).toBe('r3')
    expect(store.documentTree.map((n) => n.id)).toEqual(['r3-sec'])
    expect(store.contentHtml).toBe('<p>r3 正文</p>')
    expect(store.issues.map((i) => i.id)).toEqual(['r3-issue'])
    expect(store.auditProgress).toBe(0)
    expect(store.auditRunning).toBe(true)
  })
})

describe('useAuditStore – 审核态报告归属（auditReportId）', () => {
  beforeEach(() => {
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
  })

  it('startAudit 记录审核所属报告；切换报告不改写全局审核态；resetState 清空归属', async () => {
    vi.mocked(getReport).mockImplementation(async (rid: string) => makeReport(rid))
    vi.mocked(triggerAudit).mockResolvedValue({ task_id: 'task-r1' })
    vi.mocked(getTaskProgress).mockReturnValue(new Promise(() => {}))

    const store = useAuditStore()
    await store.loadReport('r1')
    await store.startAudit('r1')
    expect(store.auditReportId).toBe('r1')
    expect(store.auditRunning).toBe(true)

    await store.loadReport('r3')
    expect(store.auditReportId).toBe('r1')
    expect(store.auditRunning).toBe(true)

    store.resetState()
    expect(store.auditReportId).toBeNull()
    expect(store.auditRunning).toBe(false)
  })
})

describe('useAuditStore – 被取代轮询的终态记录与续跑', () => {
  beforeEach(() => {
    vi.useRealTimers()
    setActivePinia(createPinia())
    vi.clearAllMocks()
    localStorage.clear()
  })

  function deferProgress() {
    let resolve!: (value: any) => void
    const promise = new Promise<any>((res) => { resolve = res })
    return { promise, resolve }
  }

  async function flushMicrotasks() {
    await new Promise((resolve) => setTimeout(resolve, 0))
  }

  function contentPayload(rid: string, html = `<p>${rid} 正文</p>`) {
    return { reportId: rid, sectionId: null, contentHtml: html, totalSections: 1, totalChars: 10 }
  }

  function issuesPayload(rid: string, issueId = `${rid}-issue`) {
    return { total: 1, page: 1, pageSize: 100, items: [{ ...makeIssue(issueId), reportId: rid }] }
  }

  function mockReportApis() {
    vi.mocked(getReport).mockImplementation(async (rid: string) => makeReport(rid))
    vi.mocked(getReportContent).mockImplementation(async (rid: string) => contentPayload(rid))
    vi.mocked(getAllIssues).mockImplementation(async (rid: string) => issuesPayload(rid))
    vi.mocked(triggerAudit).mockResolvedValue({ task_id: 'task-r1' })
  }

  async function arrangeAuditOnR1() {
    mockReportApis()
    const progress = deferProgress()
    vi.mocked(getTaskProgress).mockReturnValue(progress.promise)
    const store = useAuditStore()
    await store.loadReport('r1')
    await store.loadContent('r1')
    await store.loadIssues('r1')
    await store.startAudit('r1')
    return { store, progress }
  }

  async function openR3Fully(store: ReturnType<typeof useAuditStore>) {
    await store.loadReport('r3')
    await store.loadContent('r3')
    await store.loadIssues('r3')
  }

  it('r1 轮询在 r3 期间 completed：记录 r1 终态，不写共享状态、不以 r1 重载', async () => {
    const { store, progress } = await arrangeAuditOnR1()
    await openR3Fully(store)
    vi.mocked(getReport).mockClear()
    vi.mocked(getReportContent).mockClear()
    vi.mocked(getAllIssues).mockClear()

    progress.resolve({ status: 'completed', stages: [{ progress: 1 }, { progress: 1 }] })
    await flushMicrotasks()

    expect(store.auditOutcomes?.['r1']).toEqual({ status: 'completed', error: null })
    expect(store.auditOutcomes?.['r3']).toBeUndefined()
    expect(store.report?.id).toBe('r3')
    expect(store.documentTree.map((n) => n.id)).toEqual(['r3-sec'])
    expect(store.contentHtml).toBe('<p>r3 正文</p>')
    expect(store.issues.map((i) => i.id)).toEqual(['r3-issue'])
    expect(store.auditRunning).toBe(true)
    expect(store.auditProgress).toBe(0)
    expect(store.error).toBeNull()
    expect(vi.mocked(getReport).mock.calls.map(([rid]) => rid)).not.toContain('r1')
    expect(vi.mocked(getReportContent).mock.calls.map(([rid]) => rid)).not.toContain('r1')
    expect(vi.mocked(getAllIssues).mock.calls.map(([rid]) => rid)).not.toContain('r1')
  })

  it('r1 轮询在 r3 期间 failed：记录 r1 失败终态与文案，不污染 r3', async () => {
    const { store, progress } = await arrangeAuditOnR1()
    await openR3Fully(store)

    progress.resolve({ status: 'failed', error: 'r1 审核失败', stages: [{ progress: 1 }] })
    await flushMicrotasks()

    expect(store.auditOutcomes?.['r1']).toEqual({ status: 'failed', error: 'r1 审核失败' })
    expect(store.error).toBeNull()
    expect(store.auditRunning).toBe(true)
    expect(store.auditProgress).toBe(0)
    expect(store.report?.id).toBe('r3')
    expect(store.contentHtml).toBe('<p>r3 正文</p>')
  })

  it('被取代后轮询链继续跑：切回 r1 后进度推进并完成重载', async () => {
    vi.useFakeTimers()
    mockReportApis()
    const calls: ReturnType<typeof deferProgress>[] = []
    vi.mocked(getTaskProgress).mockImplementation(() => {
      const d = deferProgress()
      calls.push(d)
      return d.promise
    })

    const store = useAuditStore()
    await store.loadReport('r1')
    await store.loadContent('r1')
    await store.loadIssues('r1')
    await store.startAudit('r1')
    expect(calls).toHaveLength(1)

    calls[0].resolve({ status: 'running', stages: [{ progress: 0.4 }] })
    await vi.advanceTimersByTimeAsync(1)
    expect(store.auditProgress).toBe(0.4)

    await openR3Fully(store)
    await vi.advanceTimersByTimeAsync(3000)
    expect(calls).toHaveLength(2)
    expect(store.auditProgress).toBe(0.4)
    expect(store.auditRunning).toBe(true)
    expect(store.report?.id).toBe('r3')

    await store.loadReport('r1')
    await store.loadContent('r1')
    await store.loadIssues('r1')
    calls[1].resolve({ status: 'running', stages: [{ progress: 0.7 }] })
    await vi.advanceTimersByTimeAsync(1)
    expect(store.auditProgress).toBe(0.7)
    expect(store.auditRunning).toBe(true)

    vi.mocked(getReportContent).mockImplementation(async (rid: string) => contentPayload(rid, '<p>r1 审核后正文</p>'))
    vi.mocked(getAllIssues).mockImplementation(async (rid: string) => issuesPayload(rid, 'r1-new-issue'))
    await vi.advanceTimersByTimeAsync(3000)
    expect(calls).toHaveLength(3)
    vi.mocked(getReport).mockClear()
    vi.mocked(getReportContent).mockClear()
    vi.mocked(getAllIssues).mockClear()

    calls[2].resolve({ status: 'completed', stages: [{ progress: 1 }] })
    await vi.advanceTimersByTimeAsync(1)

    expect(store.auditRunning).toBe(false)
    expect(store.auditProgress).toBe(1)
    expect(store.report?.id).toBe('r1')
    expect(store.contentHtml).toBe('<p>r1 审核后正文</p>')
    expect(store.issues.map((i) => i.id)).toEqual(['r1-new-issue'])
    expect(vi.mocked(getReport).mock.calls.map(([rid]) => rid)).toContain('r1')
    expect(vi.mocked(getReportContent).mock.calls.map(([rid]) => rid)).toContain('r1')
    expect(vi.mocked(getAllIssues).mock.calls.map(([rid]) => rid)).toContain('r1')
    expect(store.auditOutcomes?.['r1']).toEqual({ status: 'completed', error: null })
    vi.useRealTimers()
  })

  it('另一份报告开始审核后：旧链仍轮询自己的 task，终态只记在旧报告名下', async () => {
    vi.useFakeTimers()
    mockReportApis()
    const calls: { taskId: string; progress: ReturnType<typeof deferProgress> }[] = []
    vi.mocked(getTaskProgress).mockImplementation((taskId: string) => {
      const progress = deferProgress()
      calls.push({ taskId, progress })
      return progress.promise
    })

    const store = useAuditStore()
    await store.loadReport('r1')
    await store.startAudit('r1')
    expect(calls.map((c) => c.taskId)).toEqual(['task-r1'])
    calls[0].progress.resolve({ status: 'running', stages: [{ progress: 0.4 }] })
    await vi.advanceTimersByTimeAsync(1)

    await store.loadReport('r3')
    vi.mocked(triggerAudit).mockResolvedValue({ task_id: 'task-r3' })
    await store.startAudit('r3')
    expect(store.auditTaskId).toBe('task-r3')
    expect(calls.map((c) => c.taskId)).toEqual(['task-r1', 'task-r3'])
    vi.mocked(getReport).mockClear()
    vi.mocked(getReportContent).mockClear()
    vi.mocked(getAllIssues).mockClear()

    await vi.advanceTimersByTimeAsync(3000)
    expect(calls.map((c) => c.taskId)).toEqual(['task-r1', 'task-r3', 'task-r1'])

    calls[2].progress.resolve({ status: 'completed', stages: [{ progress: 1 }] })
    await vi.advanceTimersByTimeAsync(1)

    expect(store.auditOutcomes?.['r1']).toEqual({ status: 'completed', error: null })
    expect(store.auditOutcomes?.['r3']).toBeUndefined()
    expect(store.auditRunning).toBe(true)
    expect(store.auditReportId).toBe('r3')
    expect(store.auditProgress).toBe(0)
    expect(store.report?.id).toBe('r3')
    expect(store.error).toBeNull()
    expect(vi.mocked(getReport).mock.calls.map(([rid]) => rid)).not.toContain('r1')
    expect(vi.mocked(getReportContent).mock.calls.map(([rid]) => rid)).not.toContain('r1')
    expect(vi.mocked(getAllIssues).mock.calls.map(([rid]) => rid)).not.toContain('r1')
    vi.useRealTimers()
  })

  it('后启动报告先完成时，另一份仍在审核的报告保持全局 running', async () => {
    vi.useFakeTimers()
    try {
      mockReportApis()
      const calls: { taskId: string; progress: ReturnType<typeof deferProgress> }[] = []
      vi.mocked(getTaskProgress).mockImplementation((taskId: string) => {
        const progress = deferProgress()
        calls.push({ taskId, progress })
        return progress.promise
      })

      const store = useAuditStore()
      await store.loadReport('r1')
      await store.startAudit('r1')
      await store.loadReport('r3')
      vi.mocked(triggerAudit).mockResolvedValue({ task_id: 'task-r3' })
      await store.startAudit('r3')
      expect(calls.map((c) => c.taskId)).toEqual(['task-r1', 'task-r3'])

      calls[1].progress.resolve({ status: 'completed', stages: [{ progress: 1 }] })
      await vi.advanceTimersByTimeAsync(1)

      expect(store.auditOutcomes['r3']).toEqual({ status: 'completed', error: null })
      expect(store.auditOutcomes['r1']).toBeUndefined()
      expect(store.auditRunning).toBe(true)
    } finally {
      vi.useRealTimers()
    }
  })

  it('startAudit 清除该报告既有终态；resetState 清空终态映射', async () => {
    const { store, progress } = await arrangeAuditOnR1()
    await openR3Fully(store)
    progress.resolve({ status: 'completed', stages: [{ progress: 1 }] })
    await flushMicrotasks()
    expect(store.auditOutcomes?.['r1']).toEqual({ status: 'completed', error: null })

    await store.loadReport('r1')
    vi.mocked(triggerAudit).mockResolvedValue({ task_id: 'task-r1-again' })
    vi.mocked(getTaskProgress).mockReturnValue(new Promise(() => {}))
    await store.startAudit('r1')

    expect(store.auditOutcomes?.['r1']).toBeUndefined()
    expect(store.auditRunning).toBe(true)
    expect(store.auditReportId).toBe('r1')

    store.resetState()
    expect(store.auditOutcomes).toEqual({})
  })

  it('停留在 r3 时 r1 收到 running tick 仍续约轮询，完成后仍记录 r1 终态', async () => {
    vi.useFakeTimers()
    try {
      mockReportApis()
      const calls: ReturnType<typeof deferProgress>[] = []
      vi.mocked(getTaskProgress).mockImplementation(() => {
        const d = deferProgress()
        calls.push(d)
        return d.promise
      })

      const store = useAuditStore()
      await store.loadReport('r1')
      await store.startAudit('r1')
      expect(calls).toHaveLength(1)

      await openR3Fully(store)
      // 在 r3 期间解析 r1 的第 1 次 running tick（此时 superseded() === true）
      calls[0].resolve({ status: 'running', stages: [{ progress: 0.4 }] })
      await vi.advanceTimersByTimeAsync(1)
      expect(store.auditProgress).toBe(0)

      // 停留在 r3 超过 3s，旧链必须继续轮询而不是在首个 running tick 死亡
      await vi.advanceTimersByTimeAsync(3000)
      expect(calls).toHaveLength(2)

      calls[1].resolve({ status: 'completed', stages: [{ progress: 1 }] })
      await vi.advanceTimersByTimeAsync(1)
      expect(store.auditOutcomes?.['r1']).toEqual({ status: 'completed', error: null })
      expect(store.report?.id).toBe('r3')
    } finally {
      vi.useRealTimers()
    }
  })

  it('resetState 终止待调度与异常重试轮询定时器，防止僵尸轮询写回', async () => {
    vi.useFakeTimers()
    try {
      mockReportApis()
      const calls: ReturnType<typeof deferProgress>[] = []
      vi.mocked(getTaskProgress).mockImplementation(() => {
        const d = deferProgress()
        calls.push(d)
        return d.promise
      })

      const store = useAuditStore()
      await store.loadReport('r1')
      await store.startAudit('r1')
      expect(calls).toHaveLength(1)

      // 场景 A：正常 running 后调度 3000ms 定时器，期间 resetState
      calls[0].resolve({ status: 'running', stages: [{ progress: 0.5 }] })
      await vi.advanceTimersByTimeAsync(1)
      store.resetState()
      await vi.advanceTimersByTimeAsync(5000)
      expect(calls).toHaveLength(1)

      // 场景 B：轮询抛错走 5000ms 重试定时器，期间 resetState
      vi.mocked(getTaskProgress).mockRejectedValueOnce(new Error('network error'))
      await store.loadReport('r2')
      await store.startAudit('r2')
      await vi.advanceTimersByTimeAsync(1)
      expect(calls).toHaveLength(1) // rejected 走 once，未进入 calls
      const countBeforeReset = vi.mocked(getTaskProgress).mock.calls.length
      store.resetState()
      await vi.advanceTimersByTimeAsync(6000)
      expect(vi.mocked(getTaskProgress).mock.calls.length).toBe(countBeforeReset)
    } finally {
      vi.useRealTimers()
    }
  })

  it('stages 为空数组时 auditProgress 保持 0 而非 NaN', async () => {
    const { store, progress } = await arrangeAuditOnR1()
    progress.resolve({ status: 'running', stages: [] })
    await flushMicrotasks()
    expect(Number.isNaN(store.auditProgress)).toBe(false)
    expect(store.auditProgress).toBe(0)
  })

  it('auditProgressByReport 隔离多份报告进度，且 startAudit 重入守卫与缺失 task_id 均受控收口', async () => {
    mockReportApis()
    vi.mocked(triggerAudit).mockImplementation(async (rid: string) =>
      rid === 'r-missing' ? ({} as any) : { task_id: `task-${rid}` },
    )
    const pending: Record<string, ReturnType<typeof deferProgress>> = {}
    vi.mocked(getTaskProgress).mockImplementation((tid: string) => {
      pending[tid] = deferProgress()
      return pending[tid].promise
    })

    const store = useAuditStore()
    await store.loadReport('r1')
    await store.startAudit('r1')
    await store.startAudit('r1')
    expect(vi.mocked(triggerAudit).mock.calls.filter(([rid]) => rid === 'r1')).toHaveLength(1)

    pending['task-r1'].resolve({ status: 'running', stages: [{ progress: 0.6 }] })
    await flushMicrotasks()
    expect(store.auditProgressByReport['r1']).toBe(0.6)

    await store.loadReport('r2')
    await store.startAudit('r2')
    expect(store.auditProgressByReport['r2']).toBe(0)
    expect(store.auditProgressByReport['r1']).toBe(0.6)

    await store.loadReport('r-missing')
    await store.startAudit('r-missing')
    expect(store.auditRunningByReport['r-missing']).toBeUndefined()
    expect(store.auditOutcomes['r-missing']).toEqual({
      status: 'failed',
      error: '触发审核失败：未返回任务 ID',
    })
    expect(store.error).toBe('触发审核失败：未返回任务 ID')
  })

  it('_pollProgress 遇到 4xx 立即停止，5 次连续异常熔断，且完成后重载结束再写 completed 终态', async () => {
    vi.useFakeTimers()
    try {
      mockReportApis()
      // 1) HTTP 404 立即停止轮询
      vi.mocked(triggerAudit).mockResolvedValueOnce({ task_id: 'task-404' } as any)
      vi.mocked(getTaskProgress).mockRejectedValueOnce(
        Object.assign(new Error('not found'), { response: { status: 404, data: { detail: '任务已过期' } } }),
      )
      const store = useAuditStore()
      await store.loadReport('r404')
      await store.startAudit('r404')
      await vi.advanceTimersByTimeAsync(1)
      await vi.advanceTimersByTimeAsync(10000)
      expect(vi.mocked(getTaskProgress)).toHaveBeenCalledTimes(1)
      expect(store.auditRunningByReport['r404']).toBeUndefined()
      expect(store.auditOutcomes['r404']).toEqual({ status: 'failed', error: '任务已过期' })

      // 2) 连续 5 次 5xx/网络失败后熔断
      vi.mocked(getTaskProgress).mockReset()
      vi.mocked(triggerAudit).mockResolvedValueOnce({ task_id: 'task-5xx' } as any)
      vi.mocked(getTaskProgress).mockRejectedValue(new Error('gateway 502'))
      await store.loadReport('r5xx')
      await store.startAudit('r5xx')
      await vi.advanceTimersByTimeAsync(1)
      for (let i = 0; i < 6; i += 1) {
        await vi.advanceTimersByTimeAsync(5000)
      }
      expect(vi.mocked(getTaskProgress)).toHaveBeenCalledTimes(5)
      expect(store.auditRunningByReport['r5xx']).toBeUndefined()
      expect(store.auditOutcomes['r5xx']).toEqual({ status: 'failed', error: 'gateway 502' })

      // 3) completed 需等 loadReport/loadIssues/loadContent 全部完成再写入 completed outcome
      vi.mocked(getTaskProgress).mockReset()
      const prog = deferProgress()
      const holdContent = deferProgress()
      vi.mocked(triggerAudit).mockResolvedValueOnce({ task_id: 'task-post' } as any)
      vi.mocked(getTaskProgress).mockReturnValueOnce(prog.promise)
      await store.loadReport('rpost')
      await store.startAudit('rpost')
      vi.mocked(getReportContent).mockReturnValueOnce(holdContent.promise)
      prog.resolve({ status: 'completed', stages: [{ progress: 1 }] })
      await vi.advanceTimersByTimeAsync(1)
      expect(store.auditOutcomes['rpost']).toBeUndefined()
      holdContent.resolve(contentPayload('rpost'))
      await vi.advanceTimersByTimeAsync(1)
      expect(store.auditOutcomes['rpost']).toEqual({ status: 'completed', error: null })
    } finally {
      vi.useRealTimers()
    }
  })
})
