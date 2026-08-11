import type { Report, UfaPassedChapterItem, UfaSummary } from '@/api/report'

/** 快捷 chip / 手动输入拦截用的固定文案 */
export const EXTRACT_LOG_PROMPT = '查看报告提取日志'

/** 与审核工作台一致：无审核中报告时用 localStorage 恢复最近打开报告 */
export const LAST_OPENED_REPORT_KEY = 'lastOpenedReportId'

/** mockData.ts 写入的演示报告 ID，不可当作真实工作台报告 */
export const MOCK_WORKBENCH_REPORT_ID =
  '550e8400-e29b-41d4-a716-446655440000'

export interface ResolveWorkbenchReportIdInput {
  routePath: string
  routeQueryReportId?: string | null
  routeParamReportId?: string | null
  /** 工作台 composable 成功加载后同步到 store 的 ID */
  workbenchReportId?: string | null
  storeReportId?: string | null
  lastOpenedReportId?: string | null
}

function isRealReportId(id: string | null | undefined): id is string {
  return Boolean(id) && id !== MOCK_WORKBENCH_REPORT_ID
}

/**
 * 解析「审核工作台当前打开的报告」ID。
 * 优先与 useAuditWorkbench 一致：路由 reportId → 工作台已加载 ID → lastOpened。
 */
export function resolveWorkbenchReportId(
  input: ResolveWorkbenchReportIdInput,
): string | null {
  const onAudit =
    input.routePath === '/audit' || input.routePath.startsWith('/audit/')

  if (onAudit) {
    const fromRoute =
      input.routeQueryReportId || input.routeParamReportId || ''
    if (isRealReportId(fromRoute)) return fromRoute
  }

  if (isRealReportId(input.workbenchReportId)) return input.workbenchReportId
  if (isRealReportId(input.lastOpenedReportId)) return input.lastOpenedReportId
  if (isRealReportId(input.storeReportId)) return input.storeReportId
  return null
}

function formatReportLabel(report: Report): string {
  const fund = report.fund
  const fundPart = fund
    ? `${fund.code} ${fund.name}`.trim()
    : '未知基金'
  return `${fundPart} · ${report.reportType} · ${report.periodEnd}`
}

/** 从勾稽公式左侧粗解析章节标签（前端兜底，与后端 parse_token 口径接近）。 */
export function deriveChapterLabelFromFormula(formula: string): string {
  const left = (formula || '').split('=')[0] || ''
  const re =
    /(?:去年年报|前年年报|去年报|前年报|中报|四季报|三季报|二季报|一季报|4季度报|3季度报|2季度报|1季度报)_?(\d+(?:\.\d+)*)\s+([^_+\-*/(),=]+)|(\d+(?:\.\d+)*)\s+([^_+\-*/(),=]+)/
  const m = left.match(re)
  if (!m) return '未分类'
  const chapter = (m[1] || m[3] || '').trim()
  const body = (m[2] || m[4] || '').trim()
  if (!chapter || !body) return '未分类'
  return `${chapter} ${body}`
}

/** 由当期/跨期明细结果汇总通过项章节分布（API 摘要缺失时的前端兜底）。 */
export function buildPassedChapterDistributionFromResults(
  results: Array<{ status?: string; ruleCode?: string; formula?: string }>,
): UfaPassedChapterItem[] {
  const buckets = new Map<string, UfaPassedChapterItem>()
  for (const row of results) {
    const code = row.ruleCode || ''
    if (code.startsWith('UFA-EXTRACT')) continue
    const status = (row.status || '').toLowerCase()
    if (!['pass', 'passed', 'match', 'tolerance', 'success'].includes(status)) {
      continue
    }
    const label = deriveChapterLabelFromFormula(row.formula || '')
    const chapter = label === '未分类' ? '' : label.split(/\s+/)[0] || ''
    const prev = buckets.get(label)
    if (prev) prev.count += 1
    else buckets.set(label, { chapter, label, count: 1 })
  }
  return Array.from(buckets.values()).sort((a, b) => {
    if (a.label === '未分类') return 1
    if (b.label === '未分类') return -1
    return a.label.localeCompare(b.label, 'zh')
  })
}

/** 将 Channel U ufa-summary 格式化为对话 Markdown */
export function formatExtractLog(
  summary: UfaSummary,
  report: Report,
): string {
  const header = `📄 **报告提取日志**\n\n${formatReportLabel(report)}`

  if (!summary.available) {
    return [
      header,
      '',
      summary.message || '暂无 Channel U 数据稽核记录',
    ].join('\n')
  }

  const passed = summary.rulesPassed ?? 0
  const dist = summary.passedChapterDistribution ?? []
  const distTotal = dist.reduce((s, r) => s + (r.count ?? 0), 0)

  const lines: string[] = [
    header,
    '',
    '**Channel U 数据稽核摘要**',
    `- 提取字段：${summary.fieldsPersisted ?? 0}`,
    `- 通过：${passed}（当期比对 ${summary.rulesPassedCurrent ?? 0} · 跨期比对 ${summary.rulesPassedCross ?? 0}）`,
  ]

  // 紧挨「通过」展示，避免章节分布沉在消息底部不易发现
  if (dist.length > 0) {
    lines.push(
      '',
      `📍 **通过项章节分布**（共 ${distTotal || passed} 项）`,
      '',
    )
    for (const row of dist) {
      lines.push(`- ${row.label}：**${row.count}**`)
    }
    lines.push('')
  } else if (passed > 0) {
    lines.push(
      '',
      '📍 **通过项章节分布**',
      '',
      '- 暂无法从勾稽公式解析章节，请稍后重试或查看工作台「提取日志」面板',
      '',
    )
  }

  lines.push(
    `- 失败：${summary.rulesFailed ?? 0}`,
    `- 跳过：${summary.rulesSkipped ?? 0}`,
  )

  if (summary.rulesTotal != null) {
    lines.push(`- 规则总数：${summary.rulesTotal}`)
  }
  if (summary.extractionEngine) {
    lines.push(`- 引擎：${summary.extractionEngine}`)
  }
  if (summary.reconStatus) {
    lines.push(`- 勾稽状态：${summary.reconStatus}`)
  }

  return lines.join('\n')
}
