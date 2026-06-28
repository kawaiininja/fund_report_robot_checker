import { describe, expect, it } from 'vitest'

import { flashIssueTarget, findHighlightTarget, getIssueHighlightPos } from '../highlight'

describe('flashIssueTarget', () => {
  it('adds flash to the table itself when no child highlight exists', () => {
    const table = document.createElement('table')
    table.setAttribute('data-node-id', 'table_0')

    flashIssueTarget(table)

    expect(table.classList.contains('highlight-flash')).toBe(true)
  })

  it('adds flash to existing child highlights when present', () => {
    const section = document.createElement('div')
    const child = document.createElement('span')
    child.className = 'highlight-warning'
    section.appendChild(child)

    flashIssueTarget(section)

    expect(child.classList.contains('highlight-flash')).toBe(true)
    expect(section.classList.contains('highlight-flash')).toBe(false)
  })
})

describe('getIssueHighlightPos', () => {
  it('accepts camelCase highlightPos from mapped frontend issues', () => {
    const issue = { highlightPos: { type: 'table', nodeId: 'table_0' } }

    expect(getIssueHighlightPos(issue)?.nodeId).toBe('table_0')
  })

  it('accepts snake_case highlight_pos from raw backend issues', () => {
    const issue = { highlight_pos: { type: 'table', nodeId: 'table_1' } }

    expect(getIssueHighlightPos(issue)?.nodeId).toBe('table_1')
  })
})

describe('findHighlightTarget', () => {
  it('finds table anchor by data-node-id for Channel U issues', () => {
    const container = document.createElement('div')
    const table = document.createElement('table')
    table.setAttribute('data-node-id', 'table_0')
    container.appendChild(table)

    const target = findHighlightTarget(container, 'table_0')

    expect(target).toBe(table)
  })

  it('returns null when container or nodeId is missing', () => {
    expect(findHighlightTarget(null, 'table_0')).toBeNull()
    expect(findHighlightTarget(document.createElement('div'), '')).toBeNull()
  })

  it('supports end-to-end issue click highlight for table_1', () => {
    const container = document.createElement('div')
    const table = document.createElement('table')
    table.setAttribute('data-node-id', 'table_1')
    container.appendChild(table)

    const issue = { highlight_pos: { type: 'table', nodeId: 'table_1' } }
    const pos = getIssueHighlightPos(issue)
    const target = findHighlightTarget(container, pos!.nodeId)

    expect(target).toBe(table)
    flashIssueTarget(target!)
    expect(table.classList.contains('highlight-flash')).toBe(true)
  })
})
