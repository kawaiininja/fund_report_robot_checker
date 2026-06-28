import { describe, it, expect, vi, beforeEach } from 'vitest'

const mockGet = vi.fn()
const mockPost = vi.fn()

vi.mock('../client', () => ({
  default: {
    get: (...args: unknown[]) => mockGet(...args),
    post: (...args: unknown[]) => mockPost(...args),
  },
}))

describe('UFA rules API', () => {
  beforeEach(() => {
    mockGet.mockReset()
    mockPost.mockReset()
  })

  it('getUfaRulesStatus calls /rules/ufa/status', async () => {
    mockGet.mockResolvedValue({
      data: {
        loaded: true,
        reconciliation_current: 12,
        formulas_cached: 10,
        parse_errors: [],
        success: true,
      },
    })

    const { getUfaRulesStatus } = await import('../rule')
    const status = await getUfaRulesStatus()

    expect(mockGet).toHaveBeenCalledWith('/rules/ufa/status')
    expect(status.reconciliationCurrent).toBe(12)
    expect(status.success).toBe(true)
  })

  it('reloadUfaRules calls POST /rules/ufa-reload', async () => {
    mockPost.mockResolvedValue({
      data: {
        loaded: true,
        reconciliation_current: 12,
        reconciliation_cross: 4,
        extraction_tables: 8,
        fund_count: 3,
        formulas_cached: 10,
        parse_errors: [],
        success: true,
      },
    })

    const { reloadUfaRules } = await import('../rule')
    const result = await reloadUfaRules()

    expect(mockPost).toHaveBeenCalledWith('/rules/ufa-reload')
    expect(result.reconciliationCurrent).toBe(12)
    expect(result.success).toBe(true)
  })

  it('reloadUfaRules surfaces parse errors from 422 response', async () => {
    const axiosError = {
      response: {
        status: 422,
        data: {
          detail: {
            code: 'UFA_RULES_RELOAD_PARTIAL',
            message: 'UFA 规则已重载，但存在加载警告或公式预编译错误',
            result: {
              loaded: true,
              parse_errors: [{ rule_no: 'BAD-001', message: 'syntax error' }],
              success: false,
            },
          },
        },
      },
    }
    mockPost.mockRejectedValue(axiosError)

    const { reloadUfaRules, UfaRulesReloadError } = await import('../rule')

    await expect(reloadUfaRules()).rejects.toBeInstanceOf(UfaRulesReloadError)
    await expect(reloadUfaRules()).rejects.toMatchObject({
      parseErrors: [{ ruleNo: 'BAD-001', message: 'syntax error' }],
    })
  })
})
