import type { IssueSeverityStack, RobotDimension, TrendPoint } from '@/api/analytics'
import { WEEK_DAYS } from './constants'

/** 审核量趋势双折线 */
export function buildTrendOption(data: TrendPoint[]): Record<string, unknown> {
  return {
    color: ['#6366F1', '#10B981'],
    tooltip: { trigger: 'axis' },
    legend: { data: ['总审核量', '自动通过'], bottom: 0 },
    grid: { left: 40, right: 16, top: 24, bottom: 40 },
    xAxis: {
      type: 'category',
      boundaryGap: false,
      data: data.map((d) => d.date),
      axisLabel: { color: '#94A3B8', fontSize: 10 },
    },
    yAxis: {
      type: 'value',
      minInterval: 1,
      splitLine: { lineStyle: { color: '#E2E8F0' } },
      axisLabel: { color: '#94A3B8', fontSize: 10 },
    },
    series: [
      {
        name: '总审核量',
        type: 'line',
        smooth: true,
        symbolSize: 6,
        data: data.map((d) => d.count),
      },
      {
        name: '自动通过',
        type: 'line',
        smooth: true,
        symbolSize: 4,
        lineStyle: { type: 'dashed' },
        data: data.map((d) => d.autoPass),
      },
    ],
  }
}

/** 问题严重度横向堆叠条 */
export function buildSeverityOption(data: IssueSeverityStack[]): Record<string, unknown> {
  const labels = data.map((d) => d.type)
  return {
    tooltip: { trigger: 'axis', axisPointer: { type: 'shadow' } },
    legend: { data: ['严重', '警告', '提示'], bottom: 0 },
    grid: { left: 72, right: 24, top: 16, bottom: 40 },
    xAxis: { type: 'value', minInterval: 1, splitLine: { lineStyle: { color: '#E2E8F0' } } },
    yAxis: {
      type: 'category',
      data: labels,
      axisLabel: { color: '#475569', fontSize: 11 },
    },
    series: [
      {
        name: '严重',
        type: 'bar',
        stack: 'total',
        barWidth: 18,
        itemStyle: { color: '#EF4444' },
        data: data.map((d) => d.danger),
      },
      {
        name: '警告',
        type: 'bar',
        stack: 'total',
        itemStyle: { color: '#F59E0B' },
        data: data.map((d) => d.warning),
      },
      {
        name: '提示',
        type: 'bar',
        stack: 'total',
        itemStyle: { color: '#3B82F6' },
        data: data.map((d) => d.info),
      },
    ],
  }
}

/** 审文能力雷达 */
export function buildRadarOption(dimensions: RobotDimension[]): Record<string, unknown> {
  const indicators = dimensions.map((d) => ({ name: d.label, max: 100 }))
  return {
    color: ['#6366F1'],
    tooltip: {},
    radar: {
      indicator: indicators.length > 0 ? indicators : [{ name: '-', max: 100 }],
      radius: '62%',
      splitNumber: 5,
      axisName: { color: '#475569', fontSize: 11 },
      splitLine: { lineStyle: { color: '#E2E8F0' } },
      splitArea: { areaStyle: { color: ['#fff', '#F8FAFC'] } },
    },
    series: [
      {
        type: 'radar',
        data: [
          {
            value: dimensions.map((d) => d.value),
            name: '能力得分',
            areaStyle: { color: 'rgba(99, 102, 241, 0.15)' },
            lineStyle: { width: 2 },
          },
        ],
      },
    ],
  }
}

/** 7×24 处理节奏热力图；matrix[day][hour] */
export function buildHeatmapOption(matrix: number[][]): Record<string, unknown> {
  const hours = Array.from({ length: 24 }, (_, i) => `${i}:00`)
  const data: [number, number, number][] = []
  let maxVal = 1
  for (let d = 0; d < matrix.length; d++) {
    const row = matrix[d] || []
    for (let h = 0; h < 24; h++) {
      const v = row[h] ?? 0
      data.push([h, d, v])
      if (v > maxVal) maxVal = v
    }
  }

  return {
    tooltip: {
      position: 'top',
      formatter: (params: { value?: number[] }) => {
        const v = params.value || [0, 0, 0]
        return `${WEEK_DAYS[v[1] as number] || ''} ${v[0]}:00 — ${v[2]} 份`
      },
    },
    grid: { left: 40, right: 16, top: 8, bottom: 48 },
    xAxis: {
      type: 'category',
      data: hours,
      splitArea: { show: false },
      axisLabel: {
        color: '#94A3B8',
        fontSize: 9,
        interval: 2,
      },
    },
    yAxis: {
      type: 'category',
      data: WEEK_DAYS,
      axisLabel: { color: '#94A3B8', fontSize: 10 },
    },
    visualMap: {
      min: 0,
      max: maxVal,
      calculable: false,
      orient: 'horizontal',
      left: 'center',
      bottom: 0,
      inRange: {
        color: ['#F3F4F6', '#DBEAFE', '#93C5FD', '#6366F1', '#4338CA'],
      },
      textStyle: { color: '#94A3B8', fontSize: 10 },
    },
    series: [
      {
        type: 'heatmap',
        data,
        emphasis: {
          itemStyle: { shadowBlur: 4, shadowColor: 'rgba(0,0,0,0.2)' },
        },
      },
    ],
  }
}
