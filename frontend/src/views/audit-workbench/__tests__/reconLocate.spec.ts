import { describe, it, expect, beforeEach } from 'vitest'
import { findTableCell, focusReconLeftItem } from '../highlight'
import { nextLeftItemIndex, shortUfaKey } from '../reconLocate'
import type { UfaReconciliationLeftItem } from '@/api/report'

Element.prototype.scrollTo = () => {}

function buildDoc(): HTMLElement {
  const el = document.createElement('div')
  el.innerHTML = `
    <table data-node-id="table_5">
      <tr><th>项目</th><th>期末</th></tr>
      <tr><td>货币资金</td><td>9,999.00</td></tr>
      <tr><td>应收账款</td><td>1,234.56</td></tr>
    </table>
    <table data-node-id="table_6">
      <tr><td>其他</td><td>1,234.56</td></tr>
    </table>`
  return el
}

describe('findTableCell', () => {
  let doc: HTMLElement
  beforeEach(() => { doc = buildDoc() })

  it('locates the exact cell by table index + row + col', () => {
    const cell = findTableCell(doc, 5, 2, 1)
    expect(cell?.textContent).toBe('1,234.56')
  })

  it('returns null for out-of-range row/col or missing table', () => {
    expect(findTableCell(doc, 5, 9, 1)).toBeNull()
    expect(findTableCell(doc, 5, 1, 9)).toBeNull()
    expect(findTableCell(doc, 99, 0, 0)).toBeNull()
    expect(findTableCell(doc, null, 0, 0)).toBeNull()
    expect(findTableCell(null, 5, 0, 0)).toBeNull()
  })
})

describe('focusReconLeftItem', () => {
  let doc: HTMLElement
  beforeEach(() => {
    doc = buildDoc()
    document.body.innerHTML = ''
    document.body.appendChild(doc)
  })

  const item = (over: Partial<UfaReconciliationLeftItem> = {}): UfaReconciliationLeftItem => ({
    ufaKey: '4.1_应收账款_期末', tableIndex: 5, row: 2, col: 1, cellText: '1,234.56', ...over,
  })

  it('highlights the exact cell and returns true', () => {
    const ok = focusReconLeftItem(doc, item())
    expect(ok).toBe(true)
    const cell = findTableCell(doc, 5, 2, 1)!
    expect(cell.classList.contains('highlight-flash')).toBe(true)
  })

  it('falls back to cellText search when table_index missing', () => {
    const ok = focusReconLeftItem(doc, item({ tableIndex: null }))
    expect(ok).toBe(true)
  })

  it('returns false when nothing matches', () => {
    expect(focusReconLeftItem(doc, item({ tableIndex: 99, cellText: '不存在值' }))).toBe(false)
  })
})

describe('nextLeftItemIndex', () => {
  it('cycles forward and backward', () => {
    expect(nextLeftItemIndex(0, 3, 1)).toBe(1)
    expect(nextLeftItemIndex(2, 3, 1)).toBe(0)
    expect(nextLeftItemIndex(0, 3, -1)).toBe(2)
  })
  it('stays at 0 for single item', () => {
    expect(nextLeftItemIndex(0, 1, 1)).toBe(0)
  })
})

describe('shortUfaKey', () => {
  it('shows the item segment of the UFA address', () => {
    expect(shortUfaKey('4.1 资产负债表_应收账款_期末')).toBe('应收账款')
  })
  it('handles share segment before item', () => {
    expect(shortUfaKey('表_（份额一）_项目_期间')).toBe('项目')
  })
  it('strips trailing _subX suffix and picks item segment', () => {
    expect(shortUfaKey('表_项目_期间_sub1')).toBe('项目')
    expect(shortUfaKey('表_（份额一）_项目_期间_sub1')).toBe('项目')
  })
  it('strips multiple trailing _subX suffixes', () => {
    expect(shortUfaKey('表_项目_期间_sub1_sub2')).toBe('项目')
  })
  it('truncates long text', () => {
    expect(shortUfaKey('一个很长很长的项目名超过了限制', 6)).toBe('一个很长很…')
  })
})
