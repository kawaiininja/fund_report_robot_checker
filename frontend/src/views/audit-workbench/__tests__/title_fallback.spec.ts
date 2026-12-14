import { describe, it, expect } from 'vitest'
import { focusIssueHighlight } from '@/views/audit-workbench/highlight'

describe('focusIssueHighlight sectionTitle fallback', () => {
  it('falls back to sectionTitle text search when nodeId not in DOM', () => {
    // 模拟012896场景：DOM中只有sec52，没有sec169
    const container = document.createElement('div')
    const sec52 = document.createElement('div')
    sec52.setAttribute('data-node-id', 'sec52')
    sec52.innerHTML = '<h2>§10 重大事件揭示</h2><p>报告期内无重大事件</p>'
    container.appendChild(sec52)
    ;(container as any).scrollTo = () => {}
    container.scrollTop = 0

    // issue: highlightPos.nodeId=sec169.p0（DOM中不存在），sectionTitle=§10 重大事件揭示
    const issue = {
      highlightPos: { type: 'text', nodeId: 'sec169.p0' },
      section: 'sec169',
      sectionTitle: '§10 重大事件揭示',
    }
    const result = focusIssueHighlight(container, issue)
    expect(result).toMatchObject({ ok: true, containerFocused: true, target: sec52, marks: [] })
  })

  it('falls back to sectionTitle when highlightPos is null', () => {
    const container = document.createElement('div')
    const node = document.createElement('div')
    node.setAttribute('data-node-id', 'sec30')
    node.textContent = '§11 重大事件揭示 报告期内无重大事件'
    container.appendChild(node)
    ;(container as any).scrollTo = () => {}

    const issue = {
      highlightPos: null,
      section: 'sec193',
      sectionTitle: '§11 重大事件揭示',
    }
    const result = focusIssueHighlight(container, issue)
    expect(result).toMatchObject({ ok: true, containerFocused: true, target: node, marks: [] })
  })

  it('returns no-anchor without container focus when no match at all', () => {
    const container = document.createElement('div')
    const node = document.createElement('div')
    node.setAttribute('data-node-id', 'sec1')
    node.textContent = '重要提示'
    container.appendChild(node)

    const issue = {
      highlightPos: { type: 'text', nodeId: 'sec999.p0' },
      section: 'sec999',
      sectionTitle: '不存在的章节XYZ',
    }
    const result = focusIssueHighlight(container, issue)
    expect(result).toMatchObject({ ok: false, containerFocused: false, reason: 'no-anchor', target: null, marks: [] })
  })

  it('still uses exact nodeId match when available', () => {
    const container = document.createElement('div')
    const exact = document.createElement('div')
    exact.setAttribute('data-node-id', 'sec169.p0')
    exact.textContent = '重大事件'
    container.appendChild(exact)
    ;(container as any).scrollTo = () => {}

    const issue = {
      highlightPos: { type: 'text', nodeId: 'sec169.p0' },
      sectionTitle: '§10 重大事件揭示',
    }
    const result = focusIssueHighlight(container, issue)
    expect(result).toMatchObject({ ok: true, containerFocused: true, target: exact, marks: [] })
  })
})
