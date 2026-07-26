import { describe, expect, it } from 'vitest'
import { buildHeatmapOption, buildRadarOption, buildSeverityOption, buildTrendOption } from '../chartOptions'

describe('analytics chartOptions', () => {
  it('buildTrendOption maps series', () => {
    const opt = buildTrendOption([
      { date: '01-01', count: 3, autoPass: 1 },
      { date: '01-02', count: 5, autoPass: 2 },
    ])
    expect((opt.series as any[])[0].data).toEqual([3, 5])
    expect((opt.series as any[])[1].data).toEqual([1, 2])
  })

  it('buildSeverityOption stacks three severities', () => {
    const opt = buildSeverityOption([
      { type: '数值比对', danger: 1, warning: 2, info: 3 },
    ])
    expect((opt.yAxis as any).data).toEqual(['数值比对'])
    expect((opt.series as any[]).map((s) => s.name)).toEqual(['严重', '警告', '提示'])
  })

  it('buildRadarOption uses dimension labels', () => {
    const opt = buildRadarOption([
      { label: '数值勾稽', value: 80 },
      { label: '文字审核', value: 70 },
    ])
    expect((opt.radar as any).indicator).toEqual([
      { name: '数值勾稽', max: 100 },
      { name: '文字审核', max: 100 },
    ])
    expect((opt.series as any[])[0].data[0].value).toEqual([80, 70])
  })

  it('buildHeatmapOption flattens 7x24 matrix', () => {
    const matrix = Array.from({ length: 7 }, () => Array(24).fill(0))
    matrix[0][9] = 4
    const opt = buildHeatmapOption(matrix)
    const data = (opt.series as any[])[0].data as number[][]
    expect(data).toHaveLength(7 * 24)
    expect(data.find((d) => d[0] === 9 && d[1] === 0)?.[2]).toBe(4)
    expect((opt.visualMap as any).max).toBe(4)
  })
})
