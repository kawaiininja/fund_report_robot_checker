import type { AnalyticsSummary } from '@/api/analytics'

/** 快捷 chip / 手动输入拦截用的固定文案 */
export const DAILY_BRIEF_PROMPT = '生成今日简报'

function pad2(n: number): string {
  return String(n).padStart(2, '0')
}

function formatLocalDate(date: Date): string {
  return `${date.getFullYear()}-${pad2(date.getMonth() + 1)}-${pad2(date.getDate())}`
}

export function buildDailyInsight(summary: AnalyticsSummary): string {
  if (summary.periodReports === 0) {
    return '今日暂无审核数据。'
  }
  const delta = summary.deltas.reportsDeltaPct
  const parts: string[] = []
  if (delta === 0) {
    parts.push('今日审核量与昨日持平')
  } else {
    parts.push(
      `今日审核量较昨日${delta > 0 ? '上升' : '下降'} ${Math.abs(delta)}%`,
    )
  }
  parts.push(`自动通过率 ${summary.autoPassRate}%`)
  return `${parts.join('，')}。`
}

/** 将 analytics summary 格式化为对话简报 Markdown */
export function formatDailyBrief(
  summary: AnalyticsSummary,
  date: Date = new Date(),
): string {
  const zero = summary.periodReports === 0
  const rating = zero ? '-' : summary.perfRating
  return [
    `📋 **今日简报（${formatLocalDate(date)}）**`,
    '',
    '审文绩效 · 统计分析（今日）',
    `今日审核 ${summary.periodReports} 份 | 自动通过率 ${summary.autoPassRate}% | 严重问题拦截 ${summary.periodDangerHandled} 条 | 节省 ${summary.savedHours} 工时`,
    `绩效评级：**${rating}**`,
    '',
    `💡 ${buildDailyInsight(summary)}`,
  ].join('\n')
}
