import { describe, it, expect } from 'vitest'
import { buildTriageMessage, isTriageSupported } from '@/views/issuesViewTriage'

describe('issuesViewTriage', () => {
  it('数值勾稽类来源支持排查', () => {
    expect(isTriageSupported('rule')).toBe(true)
    expect(isTriageSupported('data_validator')).toBe(true)
  })

  it('文本类/人工/空来源不支持', () => {
    expect(isTriageSupported('ai_audit')).toBe(false)
    expect(isTriageSupported('channel_l')).toBe(false)
    expect(isTriageSupported('manual')).toBe(false)
    expect(isTriageSupported(null)).toBe(false)
    expect(isTriageSupported(undefined)).toBe(false)
  })

  it('buildTriageMessage 生成预设话术', () => {
    expect(buildTriageMessage('净值披露不一致')).toBe('排查一下这个问题：净值披露不一致')
  })
})
