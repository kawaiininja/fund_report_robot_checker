import { describe, expect, it } from 'vitest'
import { buildAnalyticsCsv } from '../exportAnalyticsCsv'
import { generateInsight } from '../useAnalyticsData'

describe('exportAnalyticsCsv', () => {
  it('includes kpi and trend sections', () => {
    const csv = buildAnalyticsCsv({
      quarterLabel: '近30天',
      kpi: {
        totalReports: 10,
        periodReports: 3,
        autoPassRate: 80,
        avgDuration: '1:00',
        dangerIntercept: 2,
        humanMachineConfirmRate: 50,
        savedHours: 5,
      },
      deltas: {
        reportsDeltaPct: 10,
        autoPassDeltaPp: 1,
        durationDeltaSec: 5,
        agreeDeltaPp: 0,
      },
      perfRating: 'A',
      interceptRate: 100,
      analystEquiv: 0.1,
      insight: '表现稳定',
      trend: [{ date: '01-01', count: 2, autoPass: 1 }],
      severity: [{ type: '数值比对', danger: 1, warning: 0, info: 0 }],
      radar: [{ label: '数值勾稽', value: 80 }],
      topRules: [{ id: 'R1', name: '规则1', hits: 3 }],
      timeline: [{ date: '2026-01', event: '上线', type: 'milestone' }],
      cost: [{ label: '累计节省', value: '5h', icon: '⏱️' }],
    })
    expect(csv).toContain('本周期审核,3')
    expect(csv).toContain('01-01,2,1')
    expect(csv).toContain('R1,规则1,3')
    expect(csv).toContain('表现稳定')
  })
})

describe('generateInsight', () => {
  it('handles sparse trend', () => {
    expect(generateInsight([{ date: '01-01', count: 1, autoPass: 1 }], [])).toContain('数据积累中')
  })

  it('mentions weekend idle when heatmap weekend empty', () => {
    const trend = Array.from({ length: 14 }, (_, i) => ({
      date: `d${i}`,
      count: 10,
      autoPass: 8,
    }))
    const heatmap = Array.from({ length: 7 }, () => Array(24).fill(0))
    heatmap[0][9] = 5
    expect(generateInsight(trend, heatmap)).toContain('周末无审核活动')
  })
})
