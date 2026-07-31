import { describe, it, expect, vi, beforeEach } from 'vitest'
import {
  mapTextAuditRule,
  mapTextAuditPromptSegment,
  mapTextAuditExecParams,
  mapPromptPreview,
  listTextAuditRules,
  createTextAuditRule,
  updateTextAuditRule,
  deleteTextAuditRule,
  batchImportBannedWords,
  listTextAuditPromptSegments,
  createTextAuditPromptSegment,
  updateTextAuditPromptSegment,
  deleteTextAuditPromptSegment,
  listTextAuditExecParams,
  updateTextAuditExecParams,
  deleteTextAuditExecParam,
  previewTextAuditPrompt,
  reloadTextAuditConfig,
} from '../textAuditConfig'
import client from '../client'

vi.mock('../client', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    delete: vi.fn(),
  },
}))

describe('textAuditConfig mapXxx', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('mapTextAuditRule maps snake_case to camelCase', () => {
    const raw = {
      id: 'r-1',
      rule_type: 'dimension',
      code: 'text_compliance',
      name: '文字表述合规性',
      content: '检查禁用词',
      default_severity: 'warning',
      report_type: 'annual',
      enabled: false,
      sort_order: 2,
      version: 7,
      effective: true,
      inherited: false,
    }

    expect(mapTextAuditRule(raw)).toEqual({
      id: 'r-1',
      ruleType: 'dimension',
      code: 'text_compliance',
      name: '文字表述合规性',
      content: '检查禁用词',
      defaultSeverity: 'warning',
      reportType: 'annual',
      enabled: false,
      sortOrder: 2,
      version: 7,
      effective: true,
      inherited: false,
    })
  })

  it('mapTextAuditRule defaults missing effective/inherited to null', () => {
    const raw = {
      id: 'r-2',
      rule_type: 'banned_word',
      code: '稳赚',
      name: '稳赚',
      content: '绝对化用语',
      default_severity: 'warning',
      report_type: '',
      enabled: true,
      sort_order: 0,
      version: 1,
    }

    const mapped = mapTextAuditRule(raw)
    expect(mapped.effective).toBeNull()
    expect(mapped.inherited).toBeNull()
  })

  it('mapTextAuditPromptSegment maps snake_case to camelCase', () => {
    const raw = {
      id: 's-1',
      segment_key: 'dimension_extra',
      dimension_code: 'risk_disclosure',
      template_text: '关注 {dimension_name}',
      report_type: 'semi',
      enabled: true,
      version: 3,
    }

    expect(mapTextAuditPromptSegment(raw)).toEqual({
      id: 's-1',
      segmentKey: 'dimension_extra',
      dimensionCode: 'risk_disclosure',
      templateText: '关注 {dimension_name}',
      reportType: 'semi',
      enabled: true,
      version: 3,
    })
  })

  it('mapTextAuditExecParams maps snake_case to camelCase', () => {
    const raw = {
      id: 'e-1',
      key: 'section_timeout_sec',
      value: '120',
      report_type: 'quarterly',
      version: 5,
      description: '章节审核超时',
    }

    expect(mapTextAuditExecParams(raw)).toEqual({
      id: 'e-1',
      key: 'section_timeout_sec',
      value: '120',
      reportType: 'quarterly',
      version: 5,
      description: '章节审核超时',
    })
  })

  it('mapPromptPreview maps snake_case to camelCase', () => {
    const raw = {
      prompt: '你是审核专家...',
      report_type: 'annual',
      section_id: 'sec3',
      revision: 42,
    }

    expect(mapPromptPreview(raw)).toEqual({
      prompt: '你是审核专家...',
      reportType: 'annual',
      sectionId: 'sec3',
      revision: 42,
    })
  })
})

describe('textAuditConfig endpoints', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('listTextAuditRules passes report_type and maps items', async () => {
    vi.mocked(client.get).mockResolvedValueOnce({
      data: {
        report_type: 'annual',
        items: [
          {
            id: 'r-1', rule_type: 'dimension', code: 'format_norm', name: '格式规范性',
            content: 'c', default_severity: 'info', report_type: '', enabled: true,
            sort_order: 4, version: 1, effective: false, inherited: true,
          },
        ],
      },
    })

    const result = await listTextAuditRules('annual')

    expect(client.get).toHaveBeenCalledWith('/text-audit-config/rules', {
      params: { report_type: 'annual' },
    })
    expect(result.reportType).toBe('annual')
    expect(result.items).toHaveLength(1)
    expect(result.items[0].ruleType).toBe('dimension')
    expect(result.items[0].defaultSeverity).toBe('info')
    expect(result.items[0].inherited).toBe(true)
  })

  it('createTextAuditRule posts snake_case body with reason', async () => {
    vi.mocked(client.post).mockResolvedValueOnce({
      data: {
        id: 'r-9', rule_type: 'banned_word', code: '保本', name: '保本',
        content: '绝对化用语', default_severity: 'danger', report_type: '',
        enabled: true, sort_order: 0, version: 1,
      },
    })

    const result = await createTextAuditRule({
      ruleType: 'banned_word',
      code: '保本',
      name: '保本',
      content: '绝对化用语',
      defaultSeverity: 'danger',
      reportType: '',
      enabled: true,
      sortOrder: 0,
      reason: '新增禁用词',
    })

    expect(client.post).toHaveBeenCalledWith('/text-audit-config/rules', {
      rule_type: 'banned_word',
      code: '保本',
      name: '保本',
      content: '绝对化用语',
      default_severity: 'danger',
      report_type: '',
      enabled: true,
      sort_order: 0,
      reason: '新增禁用词',
    })
    expect(result.defaultSeverity).toBe('danger')
  })

  it('updateTextAuditRule puts expected_version and reason', async () => {
    vi.mocked(client.put).mockResolvedValueOnce({
      data: {
        id: 'r-1', rule_type: 'dimension', code: 'format_norm', name: '格式规范性',
        content: 'new', default_severity: 'warning', report_type: '', enabled: false,
        sort_order: 4, version: 2,
      },
    })

    await updateTextAuditRule('r-1', {
      content: 'new',
      enabled: false,
      expectedVersion: 1,
      reason: '调整维度描述',
    })

    expect(client.put).toHaveBeenCalledWith('/text-audit-config/rules/r-1', {
      content: 'new',
      enabled: false,
      expected_version: 1,
      reason: '调整维度描述',
    })
  })

  it('deleteTextAuditRule sends reason as query param', async () => {
    vi.mocked(client.delete).mockResolvedValueOnce({ data: { success: true, id: 'r-1' } })

    await deleteTextAuditRule('r-1', '恢复继承')

    expect(client.delete).toHaveBeenCalledWith('/text-audit-config/rules/r-1', {
      params: { reason: '恢复继承' },
    })
  })

  it('batchImportBannedWords posts text with report_type and reason', async () => {
    vi.mocked(client.post).mockResolvedValueOnce({
      data: { created: ['a', 'b'], skipped: ['c'] },
    })

    const result = await batchImportBannedWords({
      text: 'a\nb\nc',
      reportType: 'semi',
      reason: '批量导入',
    })

    expect(client.post).toHaveBeenCalledWith('/text-audit-config/rules/batch-import', {
      text: 'a\nb\nc',
      report_type: 'semi',
      reason: '批量导入',
    })
    expect(result).toEqual({ created: ['a', 'b'], skipped: ['c'] })
  })

  it('listTextAuditPromptSegments passes report_type and maps items', async () => {
    vi.mocked(client.get).mockResolvedValueOnce({
      data: {
        report_type: '',
        items: [
          {
            id: 's-1', segment_key: 'role_instruction', dimension_code: '',
            template_text: 't', report_type: '', enabled: true, version: 1,
          },
        ],
      },
    })

    const result = await listTextAuditPromptSegments('')

    expect(client.get).toHaveBeenCalledWith('/text-audit-config/prompt-segments', {
      params: { report_type: '' },
    })
    expect(result.items[0].segmentKey).toBe('role_instruction')
  })

  it('createTextAuditPromptSegment posts snake_case body', async () => {
    vi.mocked(client.post).mockResolvedValueOnce({
      data: {
        id: 's-2', segment_key: 'dimension_extra', dimension_code: 'format_norm',
        template_text: 'x', report_type: 'annual', enabled: true, version: 1,
      },
    })

    await createTextAuditPromptSegment({
      segmentKey: 'dimension_extra',
      dimensionCode: 'format_norm',
      templateText: 'x',
      reportType: 'annual',
      enabled: true,
      reason: '覆盖全局',
    })

    expect(client.post).toHaveBeenCalledWith('/text-audit-config/prompt-segments', {
      segment_key: 'dimension_extra',
      dimension_code: 'format_norm',
      template_text: 'x',
      report_type: 'annual',
      enabled: true,
      reason: '覆盖全局',
    })
  })

  it('updateTextAuditPromptSegment puts template_text and expected_version', async () => {
    vi.mocked(client.put).mockResolvedValueOnce({
      data: {
        id: 's-1', segment_key: 'role_instruction', dimension_code: '',
        template_text: 'y', report_type: '', enabled: true, version: 2,
      },
    })

    await updateTextAuditPromptSegment('s-1', {
      templateText: 'y',
      expectedVersion: 1,
      reason: '修改角色指令',
    })

    expect(client.put).toHaveBeenCalledWith('/text-audit-config/prompt-segments/s-1', {
      template_text: 'y',
      expected_version: 1,
      reason: '修改角色指令',
    })
  })

  it('deleteTextAuditPromptSegment sends reason as query param', async () => {
    vi.mocked(client.delete).mockResolvedValueOnce({ data: { success: true, id: 's-1' } })

    await deleteTextAuditPromptSegment('s-1', '恢复继承')

    expect(client.delete).toHaveBeenCalledWith('/text-audit-config/prompt-segments/s-1', {
      params: { reason: '恢复继承' },
    })
  })

  it('listTextAuditExecParams passes report_type and maps items', async () => {
    vi.mocked(client.get).mockResolvedValueOnce({
      data: {
        report_type: '',
        items: [
          {
            id: 'e-1', key: 'llm_call_timeout_sec', value: '60',
            report_type: '', version: 1, description: null,
          },
        ],
      },
    })

    const result = await listTextAuditExecParams('')

    expect(client.get).toHaveBeenCalledWith('/text-audit-config/exec-params', {
      params: { report_type: '' },
    })
    expect(result.items[0].key).toBe('llm_call_timeout_sec')
    expect(result.items[0].description).toBeNull()
  })

  it('updateTextAuditExecParams puts updates with expected_version and reason', async () => {
    vi.mocked(client.put).mockResolvedValueOnce({
      data: { report_type: 'annual', items: [] },
    })

    await updateTextAuditExecParams({
      updates: [
        { key: 'section_timeout_sec', value: 180, expectedVersion: 3 },
        { key: 'llm_call_timeout_sec', value: 90 },
      ],
      reportType: 'annual',
      reason: '调高超时',
    })

    expect(client.put).toHaveBeenCalledWith('/text-audit-config/exec-params', {
      updates: [
        { key: 'section_timeout_sec', value: 180, expected_version: 3 },
        { key: 'llm_call_timeout_sec', value: 90 },
      ],
      report_type: 'annual',
      reason: '调高超时',
    })
  })

  it('deleteTextAuditExecParam sends report_type and reason as query params', async () => {
    vi.mocked(client.delete).mockResolvedValueOnce({
      data: { success: true, key: 'section_timeout_sec', report_type: 'annual' },
    })

    await deleteTextAuditExecParam('section_timeout_sec', 'annual', '恢复继承')

    expect(client.delete).toHaveBeenCalledWith(
      '/text-audit-config/exec-params/section_timeout_sec',
      { params: { report_type: 'annual', reason: '恢复继承' } },
    )
  })

  it('previewTextAuditPrompt passes report_type and section_id and maps result', async () => {
    vi.mocked(client.get).mockResolvedValueOnce({
      data: { prompt: 'p', report_type: 'quarterly', section_id: 'sec2', revision: 9 },
    })

    const result = await previewTextAuditPrompt('quarterly', 'sec2')

    expect(client.get).toHaveBeenCalledWith('/text-audit-config/preview-prompt', {
      params: { report_type: 'quarterly', section_id: 'sec2' },
    })
    expect(result).toEqual({
      prompt: 'p',
      reportType: 'quarterly',
      sectionId: 'sec2',
      revision: 9,
    })
  })

  it('reloadTextAuditConfig posts to reload endpoint', async () => {
    vi.mocked(client.post).mockResolvedValueOnce({
      data: { reloaded: true, revision: 10, broadcast_ok: true },
    })

    const result = await reloadTextAuditConfig()

    expect(client.post).toHaveBeenCalledWith('/text-audit-config/reload')
    expect(result.reloaded).toBe(true)
  })
})
