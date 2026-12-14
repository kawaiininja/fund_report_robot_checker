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
