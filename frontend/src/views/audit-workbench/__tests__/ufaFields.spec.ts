import { describe, it, expect } from 'vitest'
import type { UfaFieldValue } from '@/api/report'

function groupUfaFields(fields: UfaFieldValue[]): Record<string, UfaFieldValue[]> {
  const groups: Record<string, UfaFieldValue[]> = {}
  for (const f of fields) {
    const cat = f.category || '其他字段'
    if (!groups[cat]) {
      groups[cat] = []
    }
    groups[cat].push(f)
  }
  return groups
}

describe('UFA fields grouping logic', () => {
  it('correctly groups fields by category name', () => {
    const sampleFields: UfaFieldValue[] = [
      {
        category: '2 基金产品概况',
        ufaAddress: 'addr1',
        label: '基金主代码',
        rawValue: '000216',
        numericValue: null,
        sourceTableIndex: null,
        sourceRow: null,
        sourceCol: null
      },
      {
        category: '2 基金产品概况',
        ufaAddress: 'addr2',
        label: '基金简称',
        rawValue: '华安黄金易(ETF联接)',
        numericValue: null,
        sourceTableIndex: null,
        sourceRow: null,
        sourceCol: null
      },
      {
        category: '5.11.3 其他资产构成',
        ufaAddress: 'addr3',
        label: '其他应收款',
        rawValue: '6.00',
        numericValue: 6,
        sourceTableIndex: null,
        sourceRow: null,
        sourceCol: null
      },
      {
        category: '',
        ufaAddress: 'addr4',
        label: '未知标签',
        rawValue: '100',
        numericValue: 100,
        sourceTableIndex: null,
        sourceRow: null,
        sourceCol: null
      }
    ]

    const grouped = groupUfaFields(sampleFields)

    expect(Object.keys(grouped)).toHaveLength(3)
    expect(grouped['2 基金产品概况']).toHaveLength(2)
    expect(grouped['5.11.3 其他资产构成']).toHaveLength(1)
    expect(grouped['其他字段']).toHaveLength(1)

    expect(grouped['2 基金产品概况'][0].label).toBe('基金主代码')
    expect(grouped['5.11.3 其他资产构成'][0].rawValue).toBe('6.00')
    expect(grouped['其他字段'][0].ufaAddress).toBe('addr4')
  })

  it('handles empty fields list', () => {
    const grouped = groupUfaFields([])
    expect(Object.keys(grouped)).toHaveLength(0)
  })
})
