import { describe, it, expect } from 'vitest'
import { sanitizeReportHtml, sanitizeChatHtml } from '@/utils/sanitize'

describe('sanitizeReportHtml', () => {
  it('returns empty string for falsy input', () => {
    expect(sanitizeReportHtml('')).toBe('')
    expect(sanitizeReportHtml(null as unknown as string)).toBe('')
  })

  it('preserves safe HTML tags', () => {
    const input = '<p>Hello <strong>world</strong></p>'
    expect(sanitizeReportHtml(input)).toBe(input)
  })

  it('removes script tags', () => {
    const input = '<p>OK</p><script>alert("xss")</script>'
    const output = sanitizeReportHtml(input)
    expect(output).not.toContain('<script>')
    expect(output).toContain('<p>OK</p>')
  })

  it('removes event handler attributes', () => {
    const input = '<div onclick="alert(1)">test</div>'
    const output = sanitizeReportHtml(input)
    expect(output).not.toContain('onclick')
    expect(output).toContain('test')
  })

  it('preserves allowed attributes like data-section', () => {
    const input = '<section data-section="s1" class="highlight">content</section>'
    expect(sanitizeReportHtml(input)).toBe(input)
  })

  it('preserves table elements', () => {
    const input = '<table><thead><tr><th>A</th></tr></thead><tbody><tr><td>1</td></tr></tbody></table>'
    expect(sanitizeReportHtml(input)).toBe(input)
  })

  it('preserves quote highlight marks and node anchors', () => {
    const input = '<div data-node-id="sec_1"><p>本基金<mark class="agent-quote-mark" data-issue-ids="i1">稳健</mark>保本收益</p></div>'
    expect(sanitizeReportHtml(input)).toBe(input)
  })

  it('strips script tags and onerror handlers from report html', () => {
    const input = '<div data-node-id="sec_1"><p>OK</p><script>alert(1)</script><img src="x" onerror="alert(1)"></div>'
    const output = sanitizeReportHtml(input)
    expect(output).not.toContain('<script')
    expect(output).not.toContain('onerror')
    expect(output).not.toContain('alert(1)')
    expect(output).toContain('data-node-id="sec_1"')
    expect(output).toContain('<p>OK</p>')
  })
})

describe('sanitizeChatHtml', () => {
  it('returns empty string for falsy input', () => {
    expect(sanitizeChatHtml('')).toBe('')
  })

  it('preserves basic formatting tags', () => {
    const input = '<b>bold</b> <em>italic</em> <code>code</code>'
    expect(sanitizeChatHtml(input)).toBe(input)
  })

  it('strips javascript: URIs from links', () => {
    const input = '<a href="javascript:alert(1)">click</a>'
    const output = sanitizeChatHtml(input)
    expect(output).not.toContain('javascript:')
    expect(output).toContain('click')
  })

  it('strips event handler attributes', () => {
    const input = '<span onmouseover="alert(1)">text</span>'
    const output = sanitizeChatHtml(input)
    expect(output).not.toContain('onmouseover')
    expect(output).toContain('text')
  })

  it('strips onerror from img tags', () => {
    const input = '<img src="x" onerror="alert(1)">'
    const output = sanitizeChatHtml(input)
    expect(output).not.toContain('onerror')
  })
})
