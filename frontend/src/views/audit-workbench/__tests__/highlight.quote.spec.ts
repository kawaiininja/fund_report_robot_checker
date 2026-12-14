import { describe, it, expect, vi } from 'vitest'
import { clearIssueHighlights, focusIssueHighlight } from '../highlight'

function issue(quote: string, startOffset?: number) {
  return {
    id: 'i1', section: 'sec_1',
    highlightPos: { type: 'text', nodeId: 'sec_1', quote, startOffset },
  }
}

it('highlights a quote across inline nodes without interpreting markup', () => {
  const container = document.createElement('div')
  const section = document.createElement('div')
  section.dataset.nodeId = 'sec_1'
  section.innerHTML = '<p>本基金<b>力争稳健</b><span>保本收益</span>的目标</p>'
  container.append(section)

  const result = focusIssueHighlight(container, issue('本基金力争稳健保本收益'))
  expect(result.ok).toBe(true)
  expect(result.containerFocused).toBe(true)
  expect(result.marks.length).toBeGreaterThan(1)
  expect(result.marks.map(mark => mark.textContent).join('')).toBe('本基金力争稳健保本收益')
  expect(section.querySelectorAll('script, img')).toHaveLength(0)

  clearIssueHighlights(container)
  expect(section.querySelectorAll('mark.agent-quote-mark')).toHaveLength(0)
})

it.each([
  [null, 'no-anchor', false],
  [document.createElement('div'), 'no-anchor', false],
])('distinguishes DOM-not-ready and missing anchors', (container, reason, focused) => {
  expect(focusIssueHighlight(container, issue('稳健保本收益'))).toMatchObject({
    ok: false, containerFocused: focused, reason,
  })
})

it('keeps container focus when only the exact quote misses', () => {
  const container = document.createElement('div')
  const section = document.createElement('div')
  section.dataset.nodeId = 'sec_1'
  section.textContent = '基金管理报告'
  container.append(section)
  expect(focusIssueHighlight(container, issue('不存在的原句'))).toMatchObject({
    ok: false, containerFocused: true, reason: 'quote-not-found',
  })
})

describe('focusIssueHighlight quote fallbacks', () => {
  it('inserts a virtual space across paragraph boundaries', () => {
    const container = document.createElement('div')
    const section = document.createElement('div')
    section.dataset.nodeId = 'sec_1'
    section.innerHTML = '<p>报告期末本基金</p><p>力争稳健保本收益</p>'
    container.append(section)

    const result = focusIssueHighlight(container, issue('本基金\n力争稳健'))
    expect(result.ok).toBe(true)
    expect(result.containerFocused).toBe(true)
    expect(result.target).toBe(section)
    expect(result.marks.map(mark => mark.textContent)).toEqual(['本基金', '力争稳健'])
  })

  it('inserts a virtual space for a br inside the same block', () => {
    const container = document.createElement('div')
    const section = document.createElement('div')
    section.dataset.nodeId = 'sec_1'
    section.innerHTML = '<p>本基金<br/>力争稳健保本收益</p>'
    container.append(section)

    const result = focusIssueHighlight(container, issue('本基金 力争稳健'))
    expect(result.ok).toBe(true)
    expect(result.marks.map(mark => mark.textContent)).toEqual(['本基金', '力争稳健'])
    expect(section.querySelectorAll('br')).toHaveLength(1)
    expect(section.querySelectorAll('script, img')).toHaveLength(0)
  })

  it('collapses repeated whitespace while matching', () => {
    const container = document.createElement('div')
    const section = document.createElement('div')
    section.dataset.nodeId = 'sec_1'
    const p = document.createElement('p')
    p.textContent = '本基金\t力争   稳健\n保本收益'
    section.append(p)
    container.append(section)

    const result = focusIssueHighlight(container, issue('本基金 力争 稳健 保本收益'))
    expect(result.ok).toBe(true)
    expect(result.marks).toHaveLength(1)
    expect(result.marks.map(mark => mark.textContent).join('')).toBe('本基金\t力争   稳健\n保本收益')
  })

  it('picks the first duplicate quote without offset and the nearest one with offset', () => {
    const container = document.createElement('div')
    const section = document.createElement('div')
    section.dataset.nodeId = 'sec_1'
    section.innerHTML = '<p>稳健保本收益说明一</p><p>中间段落内容</p><p>稳健保本收益说明二</p>'
    container.append(section)

    const first = focusIssueHighlight(container, issue('稳健保本收益'))
    expect(first.ok).toBe(true)
    expect(first.marks).toHaveLength(1)
    expect(first.marks[0].closest('p')?.textContent).toBe('稳健保本收益说明一')

    const second = focusIssueHighlight(container, {
      id: 'i1', section: 'sec_1',
      highlightPos: { type: 'text', nodeId: 'sec_1', quote: '稳健保本收益', startOffset: 20 },
    })
    expect(second.ok).toBe(true)
    expect(second.marks).toHaveLength(1)
    expect(second.marks[0].closest('p')?.textContent).toBe('稳健保本收益说明二')
    expect(section.querySelectorAll('mark.agent-quote-mark')).toHaveLength(1)
  })

  it('highlights via issue.section when highlightPos has an empty nodeId but a quote', () => {
    const container = document.createElement('div')
    const section = document.createElement('div')
    section.dataset.nodeId = 'sec_1'
    section.innerHTML = '<p>本基金力争稳健保本收益</p>'
    container.append(section)

    const result = focusIssueHighlight(container, {
      id: 'i2', section: 'sec_1',
      highlightPos: { type: 'text', nodeId: '', quote: '稳健保本收益' },
    })
    expect(result.ok).toBe(true)
    expect(result.containerFocused).toBe(true)
    expect(result.target).toBe(section)
    expect(result.marks.map(mark => mark.textContent).join('')).toBe('稳健保本收益')
    expect(section.querySelector('mark.agent-quote-mark')?.getAttribute('data-issue-ids')).toBe('i2')
  })

  it('sets data-issue-ids only when the issue has an id', () => {
    const container = document.createElement('div')
    const section = document.createElement('div')
    section.dataset.nodeId = 'sec_1'
    section.innerHTML = '<p>本基金力争稳健保本收益</p>'
    container.append(section)

    const anonymous = focusIssueHighlight(container, {
      section: 'sec_1',
      highlightPos: { type: 'text', nodeId: 'sec_1', quote: '稳健保本收益' },
    })
    expect(anonymous.ok).toBe(true)
    expect(anonymous.marks).toHaveLength(1)
    expect(anonymous.marks[0].hasAttribute('data-issue-ids')).toBe(false)

    const identified = focusIssueHighlight(container, issue('稳健保本收益'))
    expect(identified.ok).toBe(true)
    expect(identified.marks[0].getAttribute('data-issue-ids')).toBe('i1')
  })

  it('treats malicious quote markup as text without creating nodes', () => {
    const container = document.createElement('div')
    const section = document.createElement('div')
    section.dataset.nodeId = 'sec_1'
    const p = document.createElement('p')
    const payload = '<script>alert(1)</script><img src="x" onerror="alert(1)">'
    p.textContent = `报告原文 ${payload} 结束`
    section.append(p)
    container.append(section)

    const result = focusIssueHighlight(container, issue(payload))
    expect(result.ok).toBe(true)
    expect(result.marks.map(mark => mark.textContent).join('')).toBe(payload)
    expect(section.querySelectorAll('script')).toHaveLength(0)
    expect(section.querySelectorAll('img')).toHaveLength(0)
    expect(section.querySelector('[onerror]')).toBeNull()
    expect(p.textContent).toBe(`报告原文 ${payload} 结束`)
  })

  it('creates no nodes for a malicious quote that does not exist in the text', () => {
    const container = document.createElement('div')
    const section = document.createElement('div')
    section.dataset.nodeId = 'sec_1'
    section.innerHTML = '<p>基金管理报告</p>'
    container.append(section)

    const result = focusIssueHighlight(container, issue('<img src=x onerror=alert(1)>'))
    expect(result).toMatchObject({ ok: false, containerFocused: true, reason: 'quote-not-found' })
    expect(section.querySelectorAll('img, script')).toHaveLength(0)
    expect(section.querySelector('[onerror]')).toBeNull()
  })

  it('ignores script, style and textarea content while indexing text', () => {
    const container = document.createElement('div')
    const section = document.createElement('div')
    section.dataset.nodeId = 'sec_1'
    section.innerHTML = '<p>本基金<script>var hidden = 1</script><style>.x{}</style><textarea>隐藏</textarea>力争稳健</p>'
    container.append(section)

    const result = focusIssueHighlight(container, issue('本基金力争稳健'))
    expect(result.ok).toBe(true)
    expect(result.marks.map(mark => mark.textContent)).toEqual(['本基金', '力争稳健'])
  })

  it('falls back from a paragraph anchor to its section anchor', () => {
    const container = document.createElement('div')
    const section = document.createElement('div')
    section.dataset.nodeId = 'sec_1'
    section.innerHTML = '<h2>§1 重要提示</h2><p>本基金力争稳健保本收益</p>'
    const other = document.createElement('div')
    other.dataset.nodeId = 'sec_9'
    other.innerHTML = '<p>本基金力争稳健保本收益</p>'
    container.append(section, other)

    const result = focusIssueHighlight(container, {
      id: 'i3', section: 'sec_9',
      highlightPos: { type: 'text', nodeId: 'sec_1.p0', quote: '力争稳健' },
    })
    expect(result.ok).toBe(true)
    expect(result.target).toBe(section)
    expect(result.marks.map(mark => mark.textContent)).toEqual(['力争稳健'])
  })

  it('scrolls and flashes the chapter container when the quote is missing', () => {
    const container = document.createElement('div')
    Object.defineProperty(container, 'clientHeight', { value: 400 })
    container.scrollTo = vi.fn()
    container.getBoundingClientRect = () => ({ top: 0, left: 0, right: 800, bottom: 400, width: 800, height: 400 } as DOMRect)
    const section = document.createElement('div')
    section.dataset.nodeId = 'sec_1'
    section.textContent = '基金管理报告'
    container.append(section)

    const result = focusIssueHighlight(container, issue('不存在的原句'))
    expect(result).toMatchObject({ ok: false, containerFocused: true, reason: 'quote-not-found', target: section, marks: [] })
    expect(container.scrollTo).toHaveBeenCalled()
    expect(section.classList.contains('highlight-flash')).toBe(true)
  })

  it('scrolls to the first mark on an exact hit', () => {
    const container = document.createElement('div')
    container.scrollTo = vi.fn()
    container.getBoundingClientRect = () => ({ top: 0, left: 0, right: 800, bottom: 400, width: 800, height: 400 } as DOMRect)
    const section = document.createElement('div')
    section.dataset.nodeId = 'sec_1'
    section.innerHTML = '<p>本基金力争稳健保本收益</p>'
    container.append(section)

    const original = HTMLElement.prototype.getBoundingClientRect
    HTMLElement.prototype.getBoundingClientRect = function () {
      if (this.tagName === 'MARK') {
        return { top: 500, left: 0, right: 100, bottom: 520, width: 100, height: 20 } as DOMRect
      }
      return original.call(this)
    }
    try {
      const result = focusIssueHighlight(container, issue('稳健保本收益'))
      expect(result.ok).toBe(true)
      expect(container.scrollTo).toHaveBeenCalledWith({ top: 420, behavior: 'smooth' })
    } finally {
      HTMLElement.prototype.getBoundingClientRect = original
    }
  })

  it('clearIssueHighlights unwraps marks and normalizes split text nodes', () => {
    const container = document.createElement('div')
    const section = document.createElement('div')
    section.dataset.nodeId = 'sec_1'
    section.innerHTML = '<p>本基金力争稳健的目标</p>'
    container.append(section)

    const result = focusIssueHighlight(container, issue('力争稳健'))
    expect(result.ok).toBe(true)
    expect(result.marks).toHaveLength(1)
    const p = section.querySelector('p')!
    expect(p.querySelectorAll('mark.agent-quote-mark')).toHaveLength(1)

    clearIssueHighlights(container)

    expect(section.querySelectorAll('mark.agent-quote-mark')).toHaveLength(0)
    expect(p.textContent).toBe('本基金力争稳健的目标')
    expect(p.childNodes).toHaveLength(1)
    expect(p.firstChild?.nodeType).toBe(Node.TEXT_NODE)
    expect((p.firstChild as Text).data).toBe('本基金力争稳健的目标')
  })
})
