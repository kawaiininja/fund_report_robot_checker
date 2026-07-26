import { describe, it, expect } from 'vitest'
import type { UfaReconciliationResult } from '@/api/report'
import {
  filterUfaReconciliations,
  mapUfaCrossResultToCrossPanelRow,
} from '../auditPanelClassification'

describe('UFA Reconciliations Filtering', () => {
  const mockResults: UfaReconciliationResult[] = [
    {
      id: 'result-001',
      ruleCode: 'G-001',
      ruleName: '期末净值与所有者权益',
      formula: 'nav_end = total_equity',
      status: 'pass',
      severity: 'warning',
      leftValue: '100',
      rightValue: '100',
      diffValue: '0',
      message: '核对一致',
      missingFields: [],
      placeholderFields: [],
      valueOrigin: 'real',
      leftItems: [],
    },
    {
      id: 'result-002',
      ruleCode: 'G-002',
      ruleName: '其他应收款核对',
      formula: 'recv = sum_recv',
      status: 'failed',
      severity: 'danger',
      leftValue: '200',
      rightValue: '190',
      diffValue: '10',
      message: '不一致',
      missingFields: [],
      placeholderFields: [],
      valueOrigin: 'real',
      leftItems: [],
    },
    {
      id: 'result-003',
      ruleCode: 'G-003',
      ruleName: '公式解析出错规则',
      formula: 'bad_formula',
      status: 'evaluation_failed',
      severity: 'danger',
      leftValue: null,
      rightValue: null,
      diffValue: null,
      message: '公式解析异常',
      missingFields: [],
      placeholderFields: [],
      valueOrigin: 'real',
      leftItems: [],
    },
    {
      id: 'result-004',
      ruleCode: 'G-004',
      ruleName: '跳过的核对',
      formula: 'skipped_formula',
      status: 'skipped',
      severity: 'info',
      leftValue: null,
      rightValue: null,
      diffValue: null,
      message: '跳过校验',
      missingFields: [],
      placeholderFields: [],
      valueOrigin: 'real',
      leftItems: [],
    },
    {
      id: 'result-005',
      ruleCode: 'UFA-EXTRACT-001',
      ruleName: 'UFA 提取过程异常',
      formula: '',
      status: 'skipped',
      severity: 'info',
      leftValue: null,
      rightValue: null,
      diffValue: null,
      message: 'duplicate UFA values ignored: 1',
      missingFields: [],
      placeholderFields: [],
      valueOrigin: 'real',
      leftItems: [],
    },
  ]

  it('returns all non-diagnostic results when filter is "all"', () => {
    const filtered = filterUfaReconciliations(mockResults, 'all')
    expect(filtered).toHaveLength(4)
    expect(filtered[0].ruleCode).toBe('G-001')
    expect(filtered.map((r) => r.ruleCode)).not.toContain('UFA-EXTRACT-001')
  })

  it('returns only mismatch (failed or evaluation_failed) results when filter is "mismatch"', () => {
    const filtered = filterUfaReconciliations(mockResults, 'mismatch')
    expect(filtered).toHaveLength(2)
    expect(filtered.map((r) => r.ruleCode)).toEqual(['G-002', 'G-003'])
  })

  it('hides EXTRACT soft warnings even when filter is "all"', () => {
    const filtered = filterUfaReconciliations(mockResults, 'all')
    expect(filtered.every((r) => !r.ruleCode.startsWith('UFA-EXTRACT-'))).toBe(true)
  })
})

describe('UFA leftItems mapping', () => {
  it('passes leftItems through to CrossPanelRow for cross rows', () => {
    const row: UfaReconciliationResult = {
      id: 'r1', ruleCode: 'CY-001', ruleName: '跨期规则',
      formula: 'A = B', status: 'failed', severity: 'warning',
      leftValue: '1', rightValue: '2', diffValue: '1', message: null,
      missingFields: [], placeholderFields: [], valueOrigin: 'real',
      leftItems: [
        { ufaKey: 'A_项目_期间', tableIndex: 5, row: 2, col: 1, cellText: '1,234.56' },
      ],
    }
    const panelRow = mapUfaCrossResultToCrossPanelRow(row)
    expect(panelRow.leftItems).toHaveLength(1)
    expect(panelRow.leftItems?.[0].tableIndex).toBe(5)
    expect(panelRow.leftItems?.[0].cellText).toBe('1,234.56')
  })
})
