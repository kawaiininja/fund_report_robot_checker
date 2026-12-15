import { expect, it, vi } from 'vitest'
import { getAllIssues } from '../report'
import client from '../client'
import { focusIssueHighlight } from '@/views/audit-workbench/highlight'

vi.mock('../client', () => ({ default: { get: vi.fn() } }))

it('preserves quote offsets and external key through the public issue API', async () => {
  vi.mocked(client.get)
    .mockResolvedValueOnce({ data: {
      total: 1, page: 1, page_size: 100,
      items: [{
        id: 'i1', report_id: 'r1', severity: 'warning', section: 'sec_1',
        title: '保本表述', description: '问题描述', status: '待处理',
        highlight_pos: {
          type: 'text', nodeId: 'sec_1', quote: '稳健保本收益',
          startOffset: 4, endOffset: 12, externalKey: 'k1',
        },
      }],
    } })
    .mockResolvedValueOnce({ data: { total: 1, page: 2, page_size: 100, items: [] } })
  const result = await getAllIssues('r1')
  expect(result.items[0].highlightPos).toMatchObject({
    nodeId: 'sec_1', quote: '稳健保本收益', startOffset: 4, endOffset: 12, externalKey: 'k1',
  })
})

it('falls back to snake_case external_key and ignores non-string quote', async () => {
  vi.mocked(client.get).mockReset()
  vi.mocked(client.get)
    .mockResolvedValueOnce({ data: {
      total: 1, page: 1, page_size: 100,
      items: [{
        id: 'i2', report_id: 'r1', severity: 'warning', section: 'sec_2',
        title: '错别字', description: '问题描述', status: '待处理',
        highlight_pos: {
          type: 'text', nodeId: 'sec_2', quote: null,
          startOffset: 0, endOffset: 2, external_key: 'k2',
        },
      }],
    } })
    .mockResolvedValueOnce({ data: { total: 1, page: 2, page_size: 100, items: [] } })
  const result = await getAllIssues('r1')
  const pos = result.items[0].highlightPos
  expect(pos?.externalKey).toBe('k2')
  expect(pos?.quote).toBeUndefined()
})

function mockChannelLIssue(highlightPos: Record<string, unknown>) {
  vi.mocked(client.get).mockReset()
  vi.mocked(client.get)
    .mockResolvedValueOnce({ data: {
      total: 1, page: 1, page_size: 100,
      items: [{
        id: 'i-l1', report_id: 'r1', severity: 'warning', section: 'sec_1',
        section_title: '一、重要提示', title: '通道 L 检出', description: '问题描述',
        status: '待处理', issue_source: 'channel_l', highlight_pos: highlightPos,
      }],
    } })
    .mockResolvedValueOnce({ data: { total: 1, page: 2, page_size: 100, items: [] } })
}

it('maps channel L evidence_quote to quote when highlight_pos.quote is absent', async () => {
  mockChannelLIssue({ evidence_quote: '本基金力争稳健保本收益' })
  const result = await getAllIssues('r1')
  expect(result.items[0].highlightPos?.quote).toBe('本基金力争稳健保本收益')
})

it('keeps an explicit quote over evidence_quote and ignores non-string evidence', async () => {
  mockChannelLIssue({ quote: '显式原句', evidence_quote: '证据原句' })
  expect((await getAllIssues('r1')).items[0].highlightPos?.quote).toBe('显式原句')

  mockChannelLIssue({ evidence_quote: 42 })
  expect((await getAllIssues('r1')).items[0].highlightPos?.quote).toBeUndefined()

  mockChannelLIssue({ quote: '   ', evidence_quote: '空白 quote 时回退证据原句' })
  expect((await getAllIssues('r1')).items[0].highlightPos?.quote).toBe('空白 quote 时回退证据原句')
})

it('highlights the channel L evidence sentence in the report body', async () => {
  mockChannelLIssue({ evidence_quote: '本基金力争稳健保本收益' })
  const issue = (await getAllIssues('r1')).items[0]

  const container = document.createElement('div')
  const section = document.createElement('div')
  section.dataset.nodeId = 'sec_1'
  section.innerHTML = '<p>本基金力争稳健保本收益，但不保证盈利。</p>'
  container.append(section)

  const result = focusIssueHighlight(container, issue, issue.section)
  expect(result.ok).toBe(true)
  expect(result.marks.length).toBeGreaterThan(0)
  expect(result.marks.map((mark) => mark.textContent).join('')).toBe('本基金力争稳健保本收益')
})
