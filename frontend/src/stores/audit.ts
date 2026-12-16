import { defineStore } from 'pinia'
import { ref } from 'vue'
import {
  getReport,
  getReportContent,
  getAllIssues,
  triggerAudit,
  getTaskProgress,
  getUfaSummary,
  getUfaReconciliations,
  type Report,
  type DocNode,
  type Issue,
} from '@/api/report'
import { updateIssueStatus } from '@/api/issue'
import { useAppStore } from '@/stores/app'
import {
  sendRobotMessage,
  getChatHistory,
  getChatSessions,
  deleteChatSession,
  type RobotChatEvent,
  type RobotSession,
  type RobotIssueStats,
} from '@/api/robot'
import { getSummary } from '@/api/analytics'
import {
  DAILY_BRIEF_PROMPT,
  formatDailyBrief,
} from '@/views/analytics/formatDailyBrief'
import {
  EXTRACT_LOG_PROMPT,
  LAST_OPENED_REPORT_KEY,
  buildPassedChapterDistributionFromResults,
  formatExtractLog,
  resolveWorkbenchReportId,
} from '@/views/audit-workbench/formatExtractLog'
import router from '@/router'

interface ChatMessage {
  role: 'user' | 'assistant' | 'system'
  content: string
  thinking?: boolean
}

/** 通道 L 运行进度（由 channel_l_* SSE 事件驱动，对话面板内联状态条） */
interface ChannelLProgress {
  runId: string
  status: 'running' | 'succeeded' | 'partial' | 'failed' | 'cancelled'
  done: number
  total: number
  message: string
}

const ROBOT_SESSION_KEY = 'robot_session_id'

interface AuditStage {
  name: string
  label: string
  status: 'pending' | 'running' | 'completed' | 'failed'
  progress: number
}

type ErrorSource = 'report' | 'content' | 'issues' | 'audit' | 'issue-action' | null

/** 加载结果：调用方据此判断成败（错误仍按既有 setError/issuesError 语义暴露） */
export type LoadOutcome = { ok: true } | { ok: false; error: unknown }

/** 单份报告的审核终态：被取代的轮询不写共享状态，但必须留下该报告自己的结局 */
export type AuditOutcome = { status: 'completed' | 'failed'; error: string | null }

export const useAuditStore = defineStore('audit', () => {
  // 报告数据
  const report = ref<Report | null>(null)
  const documentTree = ref<DocNode[]>([])
  const selectedSectionId = ref<string | null>(null)
  const contentHtml = ref('')
  const contentTotalSections = ref(0)
  const contentTotalChars = ref(0)

  // 问题数据
  const issues = ref<Issue[]>([])
  const selectedIssueId = ref<string | null>(null)
  const issuesTotal = ref(0)

  // 审核任务
  const auditRunning = ref(false)
  const auditTaskId = ref<string | null>(null)
  const auditStages = ref<AuditStage[]>([])
  const auditProgress = ref(0)
  const auditReportId = ref<string | null>(null)
  const auditOutcomes = ref<Record<string, AuditOutcome>>({})
  const auditRunningByReport = ref<Record<string, true>>({})
  const auditProgressByReport = ref<Record<string, number>>({})

  // 审文对话
  const robotSessionId = ref<string | null>(null)
  const robotMessages = ref<ChatMessage[]>([])
  const robotLoading = ref(false)
  const robotSessions = ref<RobotSession[]>([])
  /** 审核工作台面板四维统计（严重/警告/提示/跳过），供「这份报告有什么问题」对齐面板 */
  const robotPanelIssueStats = ref<RobotIssueStats | null>(null)
  /** 当前对话绑定的排查问题 ID 与标题 */
  const robotPanelIssueId = ref<string | null>(null)
  const robotPanelIssueTitle = ref<string | null>(null)
  /** 当前对话内通道 L 运行进度（null = 无运行） */
  const robotChannelL = ref<ChannelLProgress | null>(null)
  /** 审核工作台当前成功加载的真实报告 ID（mock 不写入） */
  const workbenchReportId = ref<string | null>(null)

  // 加载状态
  const loading = ref(false)
  const error = ref<string | null>(null)
  const issuesError = ref<string | null>(null)
  const errorSource = ref<ErrorSource>(null)

  function setError(source: Exclude<ErrorSource, null>, message: string) {
    errorSource.value = source
    error.value = message
  }

  function clearSharedError() {
    error.value = null
    errorSource.value = null
  }

  // ---- Actions ----

  // 报告加载令牌：loadReport 登记当前加载目标并取新令牌，同报告的更新加载也作废旧令牌。
  // 各加载器在入口快照令牌，每个 await 之后、写共享状态之前校验，迟到响应一律丢弃。
  let reportLoadSeq = 0
  let activeReportId: string | null = null
  const reportLoadTokens = new Map<string, number>()
  let pollGeneration = 0

  function beginReportLoad(reportId: string): number {
    const token = ++reportLoadSeq
    activeReportId = reportId
    reportLoadTokens.set(reportId, token)
    return token
  }

  function isSupersededLoad(reportId: string, token: number | undefined): boolean {
    if (activeReportId !== null && activeReportId !== reportId) return true
    return reportLoadTokens.get(reportId) !== token
  }

  async function loadReport(reportId: string): Promise<LoadOutcome> {
    const token = beginReportLoad(reportId)
    const stale = () => isSupersededLoad(reportId, token)
    loading.value = true
    clearSharedError()
    try {
      const data = await getReport(reportId)
      if (stale()) return { ok: true }
      report.value = data
      documentTree.value = data.documentTree
      return { ok: true }
    } catch (e: any) {
      if (!stale()) setError('report', e.message || '加载报告失败')
      return { ok: false, error: e }
    } finally {
      if (!stale()) loading.value = false
    }
  }

  async function loadContent(reportId: string, sectionId?: string): Promise<LoadOutcome> {
    const token = reportLoadTokens.get(reportId)
    const stale = () => isSupersededLoad(reportId, token)
    try {
      const data = await getReportContent(reportId, sectionId)
      if (stale()) return { ok: true }
      contentHtml.value = data.contentHtml
      contentTotalSections.value = data.totalSections
      contentTotalChars.value = data.totalChars
      return { ok: true }
    } catch (e: any) {
      if (!stale() && e?.response?.status !== 409) {
        setError('content', e.message || '加载正文失败')
      }
      return { ok: false, error: e }
    }
  }

  async function loadIssues(reportId: string, filters?: {
    severity?: string
    status?: string
    sectionId?: string
  }): Promise<LoadOutcome> {
    const token = reportLoadTokens.get(reportId)
    const stale = () => isSupersededLoad(reportId, token)
    issuesError.value = null
    if (errorSource.value === 'issues') clearSharedError()
    try {
      const data = await getAllIssues(reportId, filters ?? {})
      if (stale()) return { ok: true }
      issues.value = data.items
      issuesTotal.value = data.total
      return { ok: true }
    } catch (e: any) {
      if (!stale()) {
        const message = e.message || '加载问题列表失败'
        issuesError.value = message
        setError('issues', message)
      }
      return { ok: false, error: e }
    }
  }

  function recordAuditOutcome(reportId: string, outcome: AuditOutcome | null) {
    const next = { ...auditOutcomes.value }
    if (outcome) next[reportId] = outcome
    else delete next[reportId]
    auditOutcomes.value = next
  }

  function updateAuditRunning(reportId: string, running: boolean): boolean {
    const next = { ...auditRunningByReport.value }
    if (running) next[reportId] = true
    else delete next[reportId]
    auditRunningByReport.value = next
    return Object.keys(next).length > 0
  }

  function updateAuditProgress(reportId: string, progress: number) {
    auditProgressByReport.value = {
      ...auditProgressByReport.value,
      [reportId]: progress,
    }
  }

  async function startAudit(reportId: string) {
    if (auditRunningByReport.value[reportId]) return
    const gen = pollGeneration
    auditReportId.value = reportId
    recordAuditOutcome(reportId, null)
    updateAuditRunning(reportId, true)
    updateAuditProgress(reportId, 0)
    auditRunning.value = true
    auditProgress.value = 0
    auditStages.value = [
      { name: 'pdf_parse', label: 'PDF 解析', status: 'pending', progress: 0 },
      { name: 'preprocess', label: '文本预处理', status: 'pending', progress: 0 },
      { name: 'rules_engine', label: '数值稽核', status: 'pending', progress: 0 },
      { name: 'llm_review', label: 'LLM 复核', status: 'pending', progress: 0 },
    ]

    try {
      const result = await triggerAudit(reportId)
      if (gen !== pollGeneration) return
      if (!result?.task_id) {
        const anyRunning = updateAuditRunning(reportId, false)
        updateAuditProgress(reportId, 0)
        const errMsg = '触发审核失败：未返回任务 ID'
        recordAuditOutcome(reportId, { status: 'failed', error: errMsg })
        auditRunning.value = anyRunning
        if (auditReportId.value === reportId && (activeReportId === null || activeReportId === reportId)) {
          setError('audit', errMsg)
        }
        return
      }
      auditTaskId.value = result.task_id
      void useAppStore().refreshAuditingCount()

      // 开始轮询进度
      _pollProgress(reportId, result.task_id, gen)
    } catch (e: any) {
      if (gen !== pollGeneration) return
      const anyRunning = updateAuditRunning(reportId, false)
      updateAuditProgress(reportId, 0)
      const errMsg = e?.message || '触发审核失败'
      recordAuditOutcome(reportId, { status: 'failed', error: errMsg })
      auditRunning.value = anyRunning
      if (auditReportId.value !== reportId) return
      if (activeReportId !== null && activeReportId !== reportId) return
      setError('audit', errMsg)
    }
  }

  async function _pollProgress(reportId: string, taskId: string, gen = pollGeneration) {
    if (!taskId) return

    // 链在被取代后继续跑（切回本报告时才能恢复实时进度），但共享状态写入一律以「本报告仍是活动报告」为门：
    // 以旧 rid 调 loadReport 会把旧报告重新登记为加载目标。终态按报告记录，供工作台反映该报告自己的结局。
    // taskId 随链固定：全局 auditTaskId 是单槽，另一份报告开始审核会改写它。
    const superseded = () => activeReportId !== null && activeReportId !== reportId
    const MAX_POLL_ERRORS = 5
    let consecutiveErrors = 0

    const poll = async () => {
      if (gen !== pollGeneration) return
      try {
        const data = await getTaskProgress(taskId)
        if (gen !== pollGeneration) return
        consecutiveErrors = 0
        const terminal = data.status === 'completed' || data.status === 'failed'
        const anyAuditRunning = terminal ? updateAuditRunning(reportId, false) : false
        const stageAvg =
          data.stages && data.stages.length > 0
            ? data.stages.reduce((sum: number, s: any) => sum + (s.progress || 0), 0) / data.stages.length
            : 0
        updateAuditProgress(
          reportId,
          data.status === 'completed' ? 1 : data.status === 'failed' ? 0 : stageAvg,
        )

        if (superseded()) {
          if (terminal) {
            recordAuditOutcome(reportId, {
              status: data.status,
              error: data.status === 'failed' ? data.error || '审核失败' : null,
            })
            void useAppStore().refreshAuditingCount()
          } else if (gen === pollGeneration) {
            setTimeout(poll, 3000)
          }
          return
        }

        auditProgress.value = stageAvg

        if (data.status === 'completed') {
          auditRunning.value = anyAuditRunning
          await loadReport(reportId)
          if (gen !== pollGeneration) return
          if (superseded()) {
            recordAuditOutcome(reportId, { status: 'completed', error: null })
            void useAppStore().refreshAuditingCount()
            return
          }
          await loadIssues(reportId)
          if (gen !== pollGeneration) return
          if (superseded()) {
            recordAuditOutcome(reportId, { status: 'completed', error: null })
            void useAppStore().refreshAuditingCount()
            return
          }
          await loadContent(reportId)
          if (gen !== pollGeneration) return
          recordAuditOutcome(reportId, { status: 'completed', error: null })
          void useAppStore().refreshAuditingCount()
          return
        } else if (data.status === 'failed') {
          auditRunning.value = anyAuditRunning
          const errMsg = data.error || '审核失败'
          recordAuditOutcome(reportId, { status: 'failed', error: errMsg })
          void useAppStore().refreshAuditingCount()
          setError('audit', errMsg)
          return
        }

        // 继续轮询
        if (gen === pollGeneration) setTimeout(poll, 3000)
      } catch (e: any) {
        if (gen !== pollGeneration) return
        const httpStatus = e?.response?.status
        consecutiveErrors += 1
        const isClientError = typeof httpStatus === 'number' && httpStatus >= 400 && httpStatus < 500
        if (isClientError || consecutiveErrors >= MAX_POLL_ERRORS) {
          const anyAuditRunning = updateAuditRunning(reportId, false)
          updateAuditProgress(reportId, 0)
          const rawDetail = e?.response?.data?.detail
          const errMsg =
            (typeof rawDetail === 'string' && rawDetail) ||
            e?.message ||
            '获取审核进度失败'
          recordAuditOutcome(reportId, { status: 'failed', error: errMsg })
          void useAppStore().refreshAuditingCount()
          if (!superseded()) {
            auditRunning.value = anyAuditRunning
            setError('audit', errMsg)
          }
          return
        }
        if (gen === pollGeneration) setTimeout(poll, 5000)
      }
    }

    poll()
  }

  async function handleIssue(issueId: string, status: string) {
    try {
      await updateIssueStatus(issueId, status)
      // 更新本地状态
      const issue = issues.value.find((i) => i.id === issueId)
      if (issue) {
        issue.status = status
      }
    } catch (e: any) {
      setError('issue-action', e.message || '处理问题失败')
    }
  }

  let robotAbortController: AbortController | null = null

  function stopRobotChat() {
    robotAbortController?.abort()
    robotAbortController = null
    robotLoading.value = false
  }

  async function generateDailyBrief() {
    if (robotLoading.value) return
    robotMessages.value.push({ role: 'user', content: DAILY_BRIEF_PROMPT })
    robotLoading.value = true
    try {
      const summary = await getSummary({ period: 'today' })
      robotMessages.value.push({
        role: 'assistant',
        content: formatDailyBrief(summary),
      })
    } catch (e: any) {
      const detail =
        e?.response?.data?.detail || e?.message || '未知错误'
      robotMessages.value.push({
        role: 'assistant',
        content: `❌ 今日简报加载失败：${detail}`,
      })
    } finally {
      robotLoading.value = false
    }
  }

  async function showReportExtractLog() {
    if (robotLoading.value) return
    robotMessages.value.push({ role: 'user', content: EXTRACT_LOG_PROMPT })
    robotLoading.value = true
    try {
      const route = router.currentRoute.value
      const rid = resolveWorkbenchReportId({
        routePath: route.path,
        routeQueryReportId: (route.query.reportId as string) || null,
        routeParamReportId: (route.params.reportId as string) || null,
        workbenchReportId: workbenchReportId.value,
        storeReportId: report.value?.id ?? null,
        lastOpenedReportId: localStorage.getItem(LAST_OPENED_REPORT_KEY),
      })
      if (!rid) {
        robotMessages.value.push({
          role: 'assistant',
          content:
            '当前审核工作台没有打开真实报告。请先在「审核工作台」打开一份报告，再点击「查看报告提取日志」。',
        })
        return
      }
      // 按解析到的工作台报告 ID 重新拉取元数据与稽核摘要，避免使用过期/mock 的 store.report
      const [current, summary] = await Promise.all([
        getReport(rid),
        getUfaSummary(rid),
      ])
      // 摘要缺章节分布时，用当期/跨期明细兜底聚合，确保机器人一定能展示
      if (
        summary.available &&
        (summary.rulesPassed ?? 0) > 0 &&
        !(summary.passedChapterDistribution?.length)
      ) {
        try {
          const [currentRecon, crossRecon] = await Promise.all([
            getUfaReconciliations(rid, 'current'),
            getUfaReconciliations(rid, 'cross'),
          ])
          summary.passedChapterDistribution =
            buildPassedChapterDistributionFromResults([
              ...currentRecon.results,
              ...crossRecon.results,
            ])
        } catch {
          // 兜底失败时仍展示摘要；formatExtractLog 会给出「暂无法解析」提示
        }
      }
      robotMessages.value.push({
        role: 'assistant',
        content: formatExtractLog(summary, current),
      })
    } catch (e: any) {
      const detail =
        e?.response?.data?.detail || e?.message || '未知错误'
      robotMessages.value.push({
        role: 'assistant',
        content: `❌ 报告提取日志加载失败：${detail}`,
      })
    } finally {
      robotLoading.value = false
    }
  }

  function setRobotPanelIssueStats(stats: RobotIssueStats | null) {
    robotPanelIssueStats.value = stats
  }

  function setRobotPanelIssueId(id: string | null, title: string | null = null) {
    robotPanelIssueId.value = id
    robotPanelIssueTitle.value = id ? title : null
  }

  function setWorkbenchReportId(id: string | null) {
    workbenchReportId.value = id
  }

  async function sendRobotChat(message: string) {
    const trimmed = message.trim()
    if (trimmed === DAILY_BRIEF_PROMPT) {
      await generateDailyBrief()
      return
    }
    if (trimmed === EXTRACT_LOG_PROMPT) {
      await showReportExtractLog()
      return
    }
    robotMessages.value.push({ role: 'user', content: message })
    robotLoading.value = true
    robotChannelL.value = null
    robotAbortController = new AbortController()

    let fullReply = ''

    try {
      await sendRobotMessage(
        robotSessionId.value,
        report.value?.id || null,
        message,
        (event: RobotChatEvent) => {
          switch (event.type) {
            case 'session':
              robotSessionId.value = event.data.session_id
              localStorage.setItem(ROBOT_SESSION_KEY, event.data.session_id)
              break
            case 'thinking':
              // 思考过程不在聊天区展示
              break
            case 'chunk':
              fullReply += event.data.content
              // 更新最后一条非 thinking 消息，或追加新消息
              const lastMsg = robotMessages.value[robotMessages.value.length - 1]
              if (lastMsg && lastMsg.role === 'assistant' && !lastMsg.thinking) {
                lastMsg.content = fullReply
              } else {
                robotMessages.value.push({ role: 'assistant', content: fullReply })
              }
              break
            case 'tool_call':
              // 工具调用事件仅透传；UI 由 channel_l_* 结构化事件驱动
              break
            case 'channel_l_started':
              robotChannelL.value = {
                runId: event.data.run_id,
                status: 'running',
                done: 0,
                total: 0,
                message: '已启动',
              }
              break
            case 'channel_l_progress':
              // 进度事件只发生在终态前，status 恒为 running
              robotChannelL.value = {
                runId: event.data.run_id,
                status: 'running',
                done: event.data.done,
                total: event.data.total,
                message: event.data.message,
              }
              break
            case 'channel_l_done':
              // 终态：继续等待 chunk 总结与 done 事件（robotLoading 由 done 收尾）
              if (robotChannelL.value && robotChannelL.value.runId === event.data.run_id) {
                robotChannelL.value = { ...robotChannelL.value, status: event.data.status }
              }
              break
            case 'done':
              robotLoading.value = false
              break
          }
        },
        robotAbortController.signal,
        robotPanelIssueStats.value,
        robotPanelIssueId.value,
      )
    } catch (e: any) {
      if (e?.name === 'AbortError') {
        // 用户主动中止：保留已流出的部分内容，状态条提示
        robotMessages.value.push({ role: 'system', content: '⏹ 已中止' })
      } else {
        robotMessages.value.push({
          role: 'assistant',
          content: `❌ 请求失败: ${e.message}`,
        })
      }
      robotLoading.value = false
    } finally {
      robotAbortController = null
    }
  }

  function newRobotChat() {
    stopRobotChat()
    robotSessionId.value = null
    robotMessages.value = []
    robotChannelL.value = null
    robotPanelIssueId.value = null
    robotPanelIssueTitle.value = null
    localStorage.removeItem(ROBOT_SESSION_KEY)
  }

  async function _loadSessionMessages(sessionId: string) {
    const res = await getChatHistory(sessionId, 50)
    robotMessages.value = (res.messages || []).map((m: any) => ({
      role: m.role as ChatMessage['role'],
      content: m.content,
    }))
  }

  async function restoreRobotChat() {
    // 面板挂载时恢复 localStorage 中的会话
    const sid = localStorage.getItem(ROBOT_SESSION_KEY)
    if (!sid || robotMessages.value.length > 0) return
    robotSessionId.value = sid
    try {
      await _loadSessionMessages(sid)
    } catch {
      // 会话失效（如已清除）时静默回退到新对话
      newRobotChat()
    }
  }

  async function loadRobotSessions() {
    const res = await getChatSessions()
    robotSessions.value = res.sessions || []
  }

  async function switchRobotSession(sessionId: string) {
    if (sessionId === robotSessionId.value) return
    stopRobotChat()
    robotSessionId.value = sessionId
    localStorage.setItem(ROBOT_SESSION_KEY, sessionId)
    robotMessages.value = []
    robotChannelL.value = null
    await _loadSessionMessages(sessionId)
  }

  async function deleteRobotSession(sessionId: string) {
    await deleteChatSession(sessionId)
    robotSessions.value = robotSessions.value.filter((s) => s.session_id !== sessionId)
    if (robotSessionId.value === sessionId) {
      newRobotChat()
    }
  }

  function selectSection(sectionId: string) {
    selectedSectionId.value = sectionId
  }

  function selectIssue(issueId: string) {
    selectedIssueId.value = issueId
  }

  function clearError() {
    clearSharedError()
    issuesError.value = null
  }

  function resetState() {
    pollGeneration += 1
    reportLoadSeq = 0
    activeReportId = null
    reportLoadTokens.clear()
    report.value = null
    documentTree.value = []
    selectedSectionId.value = null
    contentHtml.value = ''
    contentTotalSections.value = 0
    contentTotalChars.value = 0
    issues.value = []
    selectedIssueId.value = null
    issuesTotal.value = 0
    auditRunning.value = false
    auditTaskId.value = null
    auditStages.value = []
    auditProgress.value = 0
    auditReportId.value = null
    auditOutcomes.value = {}
    auditRunningByReport.value = {}
    auditProgressByReport.value = {}
    robotSessionId.value = null
    robotMessages.value = []
    robotPanelIssueStats.value = null
    robotPanelIssueId.value = null
    robotPanelIssueTitle.value = null
    workbenchReportId.value = null
    localStorage.removeItem(ROBOT_SESSION_KEY)
    stopRobotChat()
    loading.value = false
    clearSharedError()
    issuesError.value = null
  }

  return {
    // state
    report,
    documentTree,
    selectedSectionId,
    contentHtml,
    contentTotalSections,
    contentTotalChars,
    issues,
    selectedIssueId,
    issuesTotal,
    auditRunning,
    auditTaskId,
    auditStages,
    auditProgress,
    auditReportId,
    auditOutcomes,
    auditRunningByReport,
    auditProgressByReport,
    robotSessionId,
    robotMessages,
    robotLoading,
    robotSessions,
    robotPanelIssueStats,
    robotPanelIssueId,
    robotPanelIssueTitle,
    robotChannelL,
    workbenchReportId,
    loading,
    error,
    issuesError,

    // actions
    loadReport,
    loadContent,
    loadIssues,
    startAudit,
    handleIssue,
    setRobotPanelIssueStats,
    setRobotPanelIssueId,
    setWorkbenchReportId,
    sendRobotChat,
    generateDailyBrief,
    showReportExtractLog,
    stopRobotChat,
    newRobotChat,
    restoreRobotChat,
    loadRobotSessions,
    switchRobotSession,
    deleteRobotSession,
    selectSection,
    selectIssue,
    clearError,
    resetState,
  }
})
