import { describe, expect, it, vi } from 'vitest'

import {
  flashIssueTarget,
  focusIssueHighlight,
  findHighlightTarget,
  getIssueHighlightPos,
  normalizeHighlightPos,
  scrollToHighlightTarget,
} from '../highlight'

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

  it('normalizes nested node_id from backend payloads', () => {
    const pos = normalizeHighlightPos({ type: 'table', node_id: 'table_12' } as any)

    expect(pos?.nodeId).toBe('table_12')
  })

  it('keeps a position with an empty nodeId when a quote is present', () => {
    const pos = normalizeHighlightPos({ type: 'text', nodeId: '', quote: '稳健保本收益' })

    expect(pos).toMatchObject({ type: 'text', nodeId: '', quote: '稳健保本收益' })
  })

  it('returns null when nodeId and quote are both empty', () => {
    expect(normalizeHighlightPos({ type: 'text', nodeId: '', quote: '' })).toBeNull()
    expect(normalizeHighlightPos({ type: 'text', nodeId: '' })).toBeNull()
  })

  it('normalizes snake_case offsets and external key', () => {
    const pos = normalizeHighlightPos({
      type: 'text', node_id: 'sec_1', start_offset: 3, end_offset: 7, external_key: 'k2', quote: '稳健',
    } as any)

    expect(pos).toMatchObject({
      nodeId: 'sec_1', startOffset: 3, endOffset: 7, externalKey: 'k2', quote: '稳健',
    })
  })
})

describe('scrollToHighlightTarget', () => {
  it('scrolls the viewport container instead of the scaled page root', () => {
    const container = document.createElement('div')
    Object.defineProperty(container, 'clientHeight', { value: 400 })
    container.scrollTop = 0
    container.scrollTo = vi.fn()
    container.getBoundingClientRect = () => ({ top: 0, left: 0, right: 800, bottom: 400, width: 800, height: 400 } as DOMRect)

    const table = document.createElement('table')
    table.getBoundingClientRect = () => ({ top: 900, left: 0, right: 800, bottom: 980, width: 800, height: 80 } as DOMRect)

    scrollToHighlightTarget(container, table, 80)

    expect(container.scrollTo).toHaveBeenCalledWith({ top: 820, behavior: 'smooth' })
  })

  it('falls back to scrollTop when scrollTo is unavailable', () => {
    const container = document.createElement('div')
    container.getBoundingClientRect = () => ({ top: 0, left: 0, right: 800, bottom: 400, width: 800, height: 400 } as DOMRect)
    container.scrollTop = 10

    const target = document.createElement('div')
    target.getBoundingClientRect = () => ({ top: 200, left: 0, right: 800, bottom: 240, width: 800, height: 40 } as DOMRect)

    scrollToHighlightTarget(container, target, 80)

    expect(container.scrollTop).toBe(130)
  })
})

describe('focusIssueHighlight', () => {
  it('scrolls and flashes a table anchor for Channel U issues', () => {
    const container = document.createElement('div')
    Object.defineProperty(container, 'clientHeight', { value: 400 })
    container.scrollTo = vi.fn()
    container.getBoundingClientRect = () => ({ top: 0, left: 0, right: 800, bottom: 400, width: 800, height: 400 } as DOMRect)

    const table = document.createElement('table')
    table.setAttribute('data-node-id', 'table_12')
    table.getBoundingClientRect = () => ({ top: 600, left: 0, right: 800, bottom: 680, width: 800, height: 80 } as DOMRect)
    container.appendChild(table)

    const issue = { highlightPos: { type: 'table', nodeId: 'table_12' } }
    const result = focusIssueHighlight(container, issue)

    expect(result).toMatchObject({ ok: true, containerFocused: true, target: table })
    expect(result.marks).toEqual([])
    expect(container.scrollTo).toHaveBeenCalled()
    expect(table.classList.contains('table-highlight-active')).toBe(true)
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

  it('treats nodeId as a literal attribute value rather than a selector', () => {
    const container = document.createElement('div')
    const table = document.createElement('table')
    table.setAttribute('data-node-id', 'table_0')
    container.appendChild(table)

    expect(findHighlightTarget(container, 'table_0"]')).toBeNull()
    expect(findHighlightTarget(container, 'table_0, table_0')).toBeNull()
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
