import { describe, it, expect, vi, beforeEach } from 'vitest'
import { setActivePinia, createPinia } from 'pinia'

vi.mock('@/api/report', () => ({
  getReport: vi.fn(),
  getReportContent: vi.fn(),
  getAllIssues: vi.fn(),
  getIssues: vi.fn(),
  triggerAudit: vi.fn(),
  getTaskProgress: vi.fn(),
}))

vi.mock('@/api/issue', () => ({
  updateIssueStatus: vi.fn(),
}))

vi.mock('@/api/robot', () => ({
  sendRobotMessage: vi.fn(),
}))

import { useAuditStore } from '@/stores/audit'
import { getAllIssues, getReportContent } from '@/api/report'
import type { Issue } from '@/api/report'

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
