import { describe, it, expect } from 'vitest'
import {
  EXTRACT_LOG_PROMPT,
  MOCK_WORKBENCH_REPORT_ID,
  formatExtractLog,
  resolveWorkbenchReportId,
} from '../formatExtractLog'
import type { Report, UfaSummary } from '@/api/report'

function baseReport(overrides: Partial<Report> = {}): Report {
  return {
    id: 'r1',
    fund: {
      id: 'f1',
      code: '000312',
      name: '华安示例基金',
      type: null,
      manager: null,
    },
    reportType: '年报',
    periodEnd: '2025-12-31',
    status: '待审核',
    version: '1',
    fileUrl: '/tmp/x.docx',
    documentTree: [],
    issueSummary: { danger: 0, warning: 0, info: 0, skip: 0 },
    handler: null,
    createdAt: null,
    auditVerdict: null,
    ...overrides,
  }
}

describe('EXTRACT_LOG_PROMPT', () => {
  it('文案固定为查看报告提取日志', () => {
    expect(EXTRACT_LOG_PROMPT).toBe('查看报告提取日志')
  })
})

describe('resolveWorkbenchReportId', () => {
  it('在工作台路由上优先使用 query.reportId', () => {
    expect(
      resolveWorkbenchReportId({
        routePath: '/audit',
        routeQueryReportId: 'from-query',
        workbenchReportId: 'from-workbench',
        lastOpenedReportId: 'from-last',
        storeReportId: 'from-store',
      }),
    ).toBe('from-query')
  })

  it('工作台无路由 ID 时回退到 workbenchReportId', () => {
    expect(
      resolveWorkbenchReportId({
        routePath: '/audit',
        workbenchReportId: 'from-workbench',
        lastOpenedReportId: 'from-last',
      }),
    ).toBe('from-workbench')
  })

  it('非工作台页面使用 lastOpened / store，并忽略 mock ID', () => {
    expect(
      resolveWorkbenchReportId({
        routePath: '/reports',
        workbenchReportId: MOCK_WORKBENCH_REPORT_ID,
        lastOpenedReportId: 'real-last',
        storeReportId: MOCK_WORKBENCH_REPORT_ID,
      }),
    ).toBe('real-last')
  })

  it('仅有 mock ID 时返回 null', () => {
    expect(
      resolveWorkbenchReportId({
        routePath: '/audit',
        routeQueryReportId: MOCK_WORKBENCH_REPORT_ID,
        storeReportId: MOCK_WORKBENCH_REPORT_ID,
      }),
    ).toBeNull()
  })
})

describe('formatExtractLog', () => {
  it('available=false 时展示 message', () => {
    const summary: UfaSummary = {
      available: false,
      channelUSupported: true,
      message: '暂无 Channel U 提取记录',
    }
    const md = formatExtractLog(summary, baseReport())
    expect(md).toContain('报告提取日志')
    expect(md).toContain('000312 华安示例基金 · 年报 · 2025-12-31')
    expect(md).toContain('暂无 Channel U 提取记录')
    expect(md).not.toContain('提取字段')
  })

  it('available=true 时结构化展示通过拆分与通过项章节分布', () => {
    const summary: UfaSummary = {
      available: true,
      channelUSupported: true,
      fieldsPersisted: 249,
      rulesPassed: 40,
      rulesPassedCurrent: 28,
      rulesPassedCross: 12,
      rulesFailed: 3,
      rulesSkipped: 5,
      rulesTotal: 48,
      extractionEngine: 'fund_extractor',
      reconStatus: 'success',
      passedChapterDistribution: [
        {
          chapter: '3.1',
          label: '3.1 主要会计数据和财务指标',
          count: 25,
        },
        {
          chapter: '7.4',
          label: '7.4 净资产变动表',
          count: 15,
        },
      ],
    }
    const md = formatExtractLog(summary, baseReport())
    expect(md).toContain('- 提取字段：249')
    expect(md).toContain(
      '- 通过：40（当期比对 28 · 跨期比对 12）',
    )
    // 章节分布紧挨「通过」之后
    const passIdx = md.indexOf('- 通过：40')
    const chapterIdx = md.indexOf('通过项章节分布')
    const failIdx = md.indexOf('- 失败：3')
    expect(chapterIdx).toBeGreaterThan(passIdx)
    expect(failIdx).toBeGreaterThan(chapterIdx)
    expect(md).toContain('📍 **通过项章节分布**（共 40 项）')
    expect(md).toContain('- 3.1 主要会计数据和财务指标：**25**')
    expect(md).toContain('- 7.4 净资产变动表：**15**')
    expect(md).toContain('- 失败：3')
    expect(md).toContain('- 跳过：5')
    expect(md).toContain('- 引擎：fund_extractor')
    expect(md).toContain('- 勾稽状态：success')
  })

  it('有通过项但无章节数据时给出明确提示', () => {
    const md = formatExtractLog(
      {
        available: true,
        channelUSupported: true,
        rulesPassed: 5,
        rulesPassedCurrent: 5,
        rulesPassedCross: 0,
        passedChapterDistribution: [],
      },
      baseReport(),
    )
    expect(md).toContain('通过项章节分布')
    expect(md).toContain('暂无法从勾稽公式解析章节')
  })
})
