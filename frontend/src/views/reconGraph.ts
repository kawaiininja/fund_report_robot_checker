/**
 * 定期报告钩稽关系图 — 纯逻辑模块
 *
 * 定义 8 条钩稽规则、节点集合与三行布局坐标计算。
 * 被 DocsView.vue 引用渲染；独立可测（见 __tests__/reconGraph.spec.ts）。
 * 设计文档：docs/superpowers/specs/2026-07-17-doc-recon-relationship-design.md
 */

export type YearBand = 'legal' | 'current' | 'previous'
export type ReconType = 'same-year' | 'cross-year'

export interface ReconNode {
  id: string
  label: string
  subLabel?: string
  reportType: string
  yearBand: YearBand
}

export interface ReconRule {
  id: number
  from: string
  to: string
  type: ReconType
}

export interface LegalLink {
  from: string
  to: string
  label: string
}

export interface LayoutConfig {
  nodeW: number
  nodeH: number
  gapX: number
  gapY: number
  startX: number
}

export interface ReconLayout {
  positions: Record<string, { x: number; y: number }>
  nodeW: number
  nodeH: number
  svgW: number
  svgH: number
  legalNodes: ReconNode[]
  currentNodes: ReconNode[]
  prevNodes: ReconNode[]
}

// ---- 节点 ----

export const PERIODIC_NODES: ReconNode[] = [
  { id: 'q1', label: '1季报', reportType: '1季报', yearBand: 'current' },
  { id: 'q2', label: '2季报', reportType: '2季报', yearBand: 'current' },
  { id: 'mid', label: '中报', reportType: '中报', yearBand: 'current' },
  { id: 'q3', label: '3季报', reportType: '3季报', yearBand: 'current' },
  { id: 'q4', label: '4季报', reportType: '4季报', yearBand: 'current' },
  { id: 'annual', label: '年报', reportType: '年报', yearBand: 'current' },
  { id: 'prev_q4', label: '4季报', subLabel: '上年', reportType: '4季报', yearBand: 'previous' },
  { id: 'prev_annual', label: '年报', subLabel: '上年', reportType: '年报', yearBand: 'previous' },
]

export const LEGAL_NODES: ReconNode[] = [
  { id: 'contract', label: '基金合同', reportType: '法律文件', yearBand: 'legal' },
  { id: 'prospectus', label: '招募说明书', reportType: '法律文件', yearBand: 'legal' },
  { id: 'summary', label: '产品资料概要', reportType: '法律文件', yearBand: 'legal' },
]

export const LEGAL_LINKS: LegalLink[] = [
  { from: 'contract', to: 'prospectus', label: '衍生' },
  { from: 'prospectus', to: 'summary', label: '摘要' },
  { from: 'summary', to: 'q1', label: '披露' },
]

// ---- 8 条钩稽规则 ----
// from = 待核对报告；to = 参照报告；箭头方向 from → to

export const RECON_RULES: ReconRule[] = [
  { id: 1, from: 'q1', to: 'prev_q4', type: 'cross-year' },
  { id: 2, from: 'q2', to: 'q1', type: 'same-year' },
  { id: 3, from: 'mid', to: 'q2', type: 'same-year' },
  { id: 4, from: 'mid', to: 'prev_annual', type: 'cross-year' },
  { id: 5, from: 'q3', to: 'q2', type: 'same-year' },
  { id: 6, from: 'q4', to: 'q3', type: 'same-year' },
  { id: 7, from: 'annual', to: 'q4', type: 'same-year' },
  { id: 8, from: 'annual', to: 'prev_annual', type: 'cross-year' },
]

// 圆圈数字（线上规则编号标注）
export const RULE_NUMERALS: Record<number, string> = {
  1: '①', 2: '②', 3: '③', 4: '④', 5: '⑤', 6: '⑥', 7: '⑦', 8: '⑧',
}

const TOP_PAD = 16

// ---- 布局计算 ----

/**
 * 计算三行布局坐标：法律文件行（顶）→ 本年定期报告行（中）→ 上一年锚点行（底）。
 *
 * 上一年锚点对齐规则：每个上一年节点对齐到「引用它的跨年规则中 from 最靠右的本年节点」正下方，
 * 使对应跨年连线为垂直直线（prev_q4↔q1、prev_annual↔annual）。
 */
export function computeReconLayout(
  periodicNodes: ReconNode[],
  rules: ReconRule[],
  config: LayoutConfig,
  legalNodes: ReconNode[] = [],
): ReconLayout {
  const { nodeW, nodeH, gapX, gapY, startX } = config

  const legalNodesList = legalNodes.filter(n => n.yearBand === 'legal')
  const currentNodes = periodicNodes.filter(n => n.yearBand === 'current')
  const prevNodes = periodicNodes.filter(n => n.yearBand === 'previous')

  const positions: Record<string, { x: number; y: number }> = {}

  // 行1：法律文件（居中于本年行上方）
  const legalY = TOP_PAD
  const currentRowW = currentNodes.length * nodeW + Math.max(0, currentNodes.length - 1) * gapX
  const legalRowW = legalNodesList.length * nodeW + Math.max(0, legalNodesList.length - 1) * gapX
  const legalStartX = startX + Math.max(0, (currentRowW - legalRowW) / 2)
  legalNodesList.forEach((n, i) => {
    positions[n.id] = { x: legalStartX + i * (nodeW + gapX), y: legalY }
  })

  // 行2：本年定期报告（从左到右按数组顺序）
  const currentY = legalNodesList.length > 0 ? legalY + nodeH + gapY : TOP_PAD
  currentNodes.forEach((n, i) => {
    positions[n.id] = { x: startX + i * (nodeW + gapX), y: currentY }
  })

  // 行3：上一年锚点（对齐到最靠右的跨年 from 正下方）
  const prevY = currentY + nodeH + gapY
  const crossYearRules = rules.filter(r => r.type === 'cross-year')
  prevNodes.forEach(n => {
    const fromIds = crossYearRules.filter(r => r.to === n.id).map(r => r.from)
    const alignX = fromIds.length > 0
      ? Math.max(...fromIds.map(fid => positions[fid]?.x ?? startX))
      : startX
    positions[n.id] = { x: alignX, y: prevY }
  })

  // 画布尺寸
  const allXs = Object.values(positions).map(p => p.x)
  const maxX = allXs.length ? Math.max(...allXs) : 0
  const svgW = maxX + nodeW + startX
  const svgH = prevY + nodeH + TOP_PAD

  return { positions, nodeW, nodeH, svgW, svgH, legalNodes: legalNodesList, currentNodes, prevNodes }
}
