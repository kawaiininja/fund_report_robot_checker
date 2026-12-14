import { expect, it, vi } from 'vitest'
import { getAllIssues } from '../report'
import client from '../client'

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
