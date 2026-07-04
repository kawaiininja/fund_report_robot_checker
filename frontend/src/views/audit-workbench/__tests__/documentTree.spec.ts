import { describe, it, expect } from 'vitest'
import type { DocNode } from '@/api/report'

/** 与 useAuditWorkbench 中 collectExpandableNodeIds 逻辑一致 */
function collectExpandableNodeIds(nodes: DocNode[]): string[] {
  const ids: string[] = []
  for (const node of nodes) {
    if (node.children?.length) {
      ids.push(node.id)
      ids.push(...collectExpandableNodeIds(node.children))
    }
  }
  return ids
}

function renderTree(
  nodes: DocNode[],
  expandedNodes: Set<string>,
  level = 0,
): { id: string; title: string; level: number }[] {
  const result: { id: string; title: string; level: number }[] = []
  for (const node of nodes) {
    result.push({ id: node.id, title: node.title, level })
    if (node.children?.length && expandedNodes.has(node.id)) {
      result.push(...renderTree(node.children, expandedNodes, level + 1))
    }
  }
  return result
}

describe('document tree expansion', () => {
  const sampleTree: DocNode[] = [
    { id: 'sec1', title: '§1 重要提示', level: 1, pageNumber: 1, children: [] },
    {
      id: 'sec3',
      title: '§3 主要财务指标',
      level: 1,
      pageNumber: 3,
      children: [
        { id: 'sec4', title: '3.1 指标', level: 2, pageNumber: 3, children: [] },
        {
          id: 'sec5',
          title: '3.2 净值',
          level: 2,
          pageNumber: 4,
          children: [
            { id: 'sec6', title: '3.2.1 增长率', level: 3, pageNumber: 4, children: [] },
          ],
        },
      ],
    },
    { id: 'sec8', title: '§4 管理人报告', level: 1, pageNumber: 8, children: [] },
  ]

  it('expands all parent nodes so nested sections are visible', () => {
    const expanded = new Set(collectExpandableNodeIds(sampleTree))
    const flat = renderTree(sampleTree, expanded)
    expect(flat.map((n) => n.id)).toEqual(['sec1', 'sec3', 'sec4', 'sec5', 'sec6', 'sec8'])
  })

  it('collapsed parents hide nested sections (old bug symptom)', () => {
    const flat = renderTree(sampleTree, new Set())
    expect(flat.map((n) => n.id)).toEqual(['sec1', 'sec3', 'sec8'])
    expect(flat).toHaveLength(3)
  })
})
