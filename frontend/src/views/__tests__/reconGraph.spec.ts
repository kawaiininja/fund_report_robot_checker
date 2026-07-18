import { describe, expect, it } from 'vitest'

import {
  RECON_RULES,
  PERIODIC_NODES,
  LEGAL_NODES,
  LEGAL_LINKS,
  computeReconLayout,
} from '../reconGraph'

describe('RECON_RULES', () => {
  it('defines exactly 8 reconciliation rules', () => {
    expect(RECON_RULES).toHaveLength(8)
  })

  it('links 1季报 to previous-year 4季报 as cross-year (rule 1)', () => {
    const rule = RECON_RULES.find(r => r.id === 1)!
    expect(rule.from).toBe('q1')
    expect(rule.to).toBe('prev_q4')
    expect(rule.type).toBe('cross-year')
  })

  it('links 2季报 to same-year 1季报 (rule 2)', () => {
    const rule = RECON_RULES.find(r => r.id === 2)!
    expect(rule.from).toBe('q2')
    expect(rule.to).toBe('q1')
    expect(rule.type).toBe('same-year')
  })

  it('links 中报 to same-year 2季报 (rule 3)', () => {
    const rule = RECON_RULES.find(r => r.id === 3)!
    expect(rule.from).toBe('mid')
    expect(rule.to).toBe('q2')
    expect(rule.type).toBe('same-year')
  })

  it('links 中报 to previous-year 年报 as cross-year (rule 4)', () => {
    const rule = RECON_RULES.find(r => r.id === 4)!
    expect(rule.from).toBe('mid')
    expect(rule.to).toBe('prev_annual')
    expect(rule.type).toBe('cross-year')
  })

  it('links 3季报 to same-year 2季报, skipping 中报 (rule 5)', () => {
    const rule = RECON_RULES.find(r => r.id === 5)!
    expect(rule.from).toBe('q3')
    expect(rule.to).toBe('q2')
    expect(rule.type).toBe('same-year')
  })

  it('links 4季报 to same-year 3季报 (rule 6)', () => {
    const rule = RECON_RULES.find(r => r.id === 6)!
    expect(rule.from).toBe('q4')
    expect(rule.to).toBe('q3')
    expect(rule.type).toBe('same-year')
  })

  it('links 年报 to same-year 4季报 (rule 7)', () => {
    const rule = RECON_RULES.find(r => r.id === 7)!
    expect(rule.from).toBe('annual')
    expect(rule.to).toBe('q4')
    expect(rule.type).toBe('same-year')
  })

  it('links 年报 to previous-year 年报 as cross-year (rule 8)', () => {
    const rule = RECON_RULES.find(r => r.id === 8)!
    expect(rule.from).toBe('annual')
    expect(rule.to).toBe('prev_annual')
    expect(rule.type).toBe('cross-year')
  })

  it('classifies exactly 3 cross-year rules (1, 4, 8)', () => {
    const crossYear = RECON_RULES.filter(r => r.type === 'cross-year')
      .map(r => r.id)
      .sort((a, b) => a - b)
    expect(crossYear).toEqual([1, 4, 8])
  })

  it('classifies exactly 5 same-year rules (2, 3, 5, 6, 7)', () => {
    const sameYear = RECON_RULES.filter(r => r.type === 'same-year')
      .map(r => r.id)
      .sort((a, b) => a - b)
    expect(sameYear).toEqual([2, 3, 5, 6, 7])
  })
})

describe('PERIODIC_NODES', () => {
  it('contains 6 current-year nodes and 2 previous-year anchors', () => {
    const current = PERIODIC_NODES.filter(n => n.yearBand === 'current')
    const previous = PERIODIC_NODES.filter(n => n.yearBand === 'previous')
    expect(current).toHaveLength(6)
    expect(previous).toHaveLength(2)
  })

  it('includes prev_q4 and prev_annual as previous-year anchors', () => {
    const ids = PERIODIC_NODES.map(n => n.id)
    expect(ids).toContain('prev_q4')
    expect(ids).toContain('prev_annual')
  })

  it('orders current nodes chronologically q1 → q2 → mid → q3 → q4 → annual', () => {
    const current = PERIODIC_NODES.filter(n => n.yearBand === 'current')
    expect(current.map(n => n.id)).toEqual(['q1', 'q2', 'mid', 'q3', 'q4', 'annual'])
  })
})

describe('LEGAL_NODES / LEGAL_LINKS', () => {
  it('keeps 3 legal document nodes', () => {
    expect(LEGAL_NODES).toHaveLength(3)
    expect(LEGAL_NODES.map(n => n.id)).toEqual(['contract', 'prospectus', 'summary'])
  })

  it('keeps generic legal links including a 披露 link to the first periodic report', () => {
    const labels = LEGAL_LINKS.map(l => l.label)
    expect(labels).toContain('衍生')
    expect(labels).toContain('摘要')
    expect(labels).toContain('披露')
    const disclosure = LEGAL_LINKS.find(l => l.label === '披露')!
    expect(disclosure.from).toBe('summary')
    expect(disclosure.to).toBe('q1')
  })
})

describe('computeReconLayout', () => {
  const config = { nodeW: 110, nodeH: 46, gapX: 40, gapY: 60, startX: 20 }

  it('aligns prev_q4 directly below q1 so rule 1 is a vertical line', () => {
    const layout = computeReconLayout(PERIODIC_NODES, RECON_RULES, config)
    expect(layout.positions['prev_q4'].x).toBe(layout.positions['q1'].x)
  })

  it('aligns prev_annual directly below annual so rule 8 is a vertical line', () => {
    const layout = computeReconLayout(PERIODIC_NODES, RECON_RULES, config)
    expect(layout.positions['prev_annual'].x).toBe(layout.positions['annual'].x)
  })

  it('lays out current nodes left-to-right in chronological order', () => {
    const layout = computeReconLayout(PERIODIC_NODES, RECON_RULES, config)
    const order = ['q1', 'q2', 'mid', 'q3', 'q4', 'annual']
    const xs = order.map(id => layout.positions[id].x)
    for (let i = 1; i < xs.length; i++) {
      expect(xs[i]).toBeGreaterThan(xs[i - 1])
    }
  })

  it('places the previous-year row below the current-year row', () => {
    const layout = computeReconLayout(PERIODIC_NODES, RECON_RULES, config)
    expect(layout.positions['prev_q4'].y).toBeGreaterThan(layout.positions['q1'].y)
    expect(layout.positions['prev_annual'].y).toBeGreaterThan(layout.positions['annual'].y)
  })

  it('groups nodes into legal / current / previous buckets', () => {
    const layout = computeReconLayout(PERIODIC_NODES, RECON_RULES, config)
    expect(layout.currentNodes.map(n => n.id)).toEqual(['q1', 'q2', 'mid', 'q3', 'q4', 'annual'])
    expect(layout.prevNodes.map(n => n.id).sort()).toEqual(['prev_annual', 'prev_q4'])
  })

  it('computes non-zero svg dimensions', () => {
    const layout = computeReconLayout(PERIODIC_NODES, RECON_RULES, config)
    expect(layout.svgW).toBeGreaterThan(0)
    expect(layout.svgH).toBeGreaterThan(0)
  })
})
