import { describe, expect, it } from 'vitest'
import type { AnalyticsSummary } from '@/api/analytics'
import { formatDailyBrief } from '../formatDailyBrief'

function baseSummary(over: Partial<AnalyticsSummary> = {}): AnalyticsSummary {
  return {
    totalReports: 100,
    totalIssues: 10,
    totalRules: 5,
    periodReports: 12,
    periodIssues: 3,
    periodDangerCount: 4,
    periodDangerHandled: 3,
    autoPassRate: 81.5,
    avgDuration: '1:20',
    humanMachineConfirmRate: 70,
    savedHours: 18,
    interceptRate: 75,
    perfRating: 'A',
    analystEquiv: 0.3,
    dangerRate: 0.1,
    dangerCount: 1,
    deltas: {
      reportsDeltaPct: 20,
      autoPassDeltaPp: 1.5,
      durationDeltaSec: 10,
      agreeDeltaPp: 0,
    },
    ...over,
  }
}

describe('formatDailyBrief', () => {
  it('renders hero-style brief with rating and insight', () => {
    const md = formatDailyBrief(baseSummary(), new Date(2026, 6, 23))
    expect(md).toContain('今日简报（2026-07-23）')
    expect(md).toContain('今日审核 12 份')
    expect(md).toContain('自动通过率 81.5%')
    expect(md).toContain('严重问题拦截 3 条')
    expect(md).toContain('节省 18 工时')
    expect(md).toContain('绩效评级：**A**')
    expect(md).toContain('上升 20%')
    expect(md).not.toContain('累计审核')
  })

  it('handles zero reports', () => {
    const md = formatDailyBrief(
      baseSummary({ periodReports: 0, perfRating: 'C', autoPassRate: 0, savedHours: 0, periodDangerHandled: 0 }),
      new Date(2026, 6, 23),
    )
    expect(md).toContain('今日审核 0 份')
    expect(md).toContain('绩效评级：**-**')
    expect(md).toContain('今日暂无审核数据')
  })
})
