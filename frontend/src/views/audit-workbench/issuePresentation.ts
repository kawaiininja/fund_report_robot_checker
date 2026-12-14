import type { Issue, UfaReconciliationResult } from '@/api/report'

export interface IssuePresentationInput {
  issueSource?: string | null
  elementType?: string | null
  title?: string
  ruleId?: string | null
  description?: string
}

const SOURCE_LABELS: Record<string, string> = {
  data_validator: 'Channel U · 数据稽核',
  rule: '规则引擎（历史）',
  ai_audit: 'AI 审核',
  manual: '人工录入',
  channel_l: '通道 L / 审文SKILLS',
  banned_word: '禁用词扫描',
  huaanwork_compliance: 'HuaAnWork · 文字合规',
  huaanwork_typo: 'HuaAnWork · 错别字',
}

export function isChannelUIssue(issue: IssuePresentationInput): boolean {
  if (issue.issueSource === 'data_validator') return true
  if (issue.elementType === 'data') return true
  return Boolean(issue.title?.includes('数据稽核'))
}

export function getIssueSourceLabel(source?: string | null): string {
  if (!source) return ''
  return SOURCE_LABELS[source] || source
}

export function getIssueTypeLabel(issue: IssuePresentationInput): string {
  if (isChannelUIssue(issue)) return '数值稽核'
  if (issue.elementType === 'text') return '文字表述'
  return ''
}

export interface ReconField {
  label: string
  value: string
  class: string
}

/** Minimal finding shape for recon card rendering (avoids circular imports). */
export interface FindingReconSource {
  ruleCode?: string
  formula?: string
  leftValue?: string | null
  rightValue?: string | null
  diffValue?: string | null
  clusteredRuleCodes?: string[]
  description?: string
  original?: unknown
}

interface CrossLike {
  ruleCode?: string
  currentValue?: string
  previousValue?: string
  formula?: string
  source?: string
}

/** Extract structured recon fields from any panel finding (issue / UFA / cross). */
export function parseFindingReconFields(finding: FindingReconSource): ReconField[] {
  const fields: ReconField[] = []
  const seen = new Set<string>()

  const push = (label: string, value: unknown, cls = '') => {
    if (value == null || value === '') return
    const text = String(value).trim()
    if (!text || text === '—') return
    const key = `${label}:${text}`
    if (seen.has(key)) return
    seen.add(key)
    fields.push({ label, value: text, class: cls })
  }

  push('规则', finding.ruleCode && finding.ruleCode !== 'UNKNOWN' ? finding.ruleCode : null)
  if (finding.clusteredRuleCodes && finding.clusteredRuleCodes.length > 1) {
    push('规则簇', finding.clusteredRuleCodes.join(' ↔ '))
  }
  push('左值', finding.leftValue)
  push('右值', finding.rightValue)
  push('公式', finding.formula, 'recon-formula')
  push('差值', finding.diffValue, 'recon-diff')

  const original = finding.original
  if (original && typeof original === 'object') {
    if ('reportId' in original) {
      const issue = original as Issue
      const recon = issue.reconDetail || issue.highlightPos?.recon
      if (recon) {
        push('规则', recon.ruleCode)
        push('左值', recon.leftValue)
        push('右值', recon.rightValue)
        push('公式', recon.formula, 'recon-formula')
      }
      push('差值', issue.diffValue, 'recon-diff')
      if (!fields.some((f) => f.label === '左值' || f.label === '公式')) {
        for (const field of parseDescriptionReconFields(issue.description || '')) {
          push(field.label, field.value, field.class)
        }
      }
    } else if ('leftValue' in original || ('ruleCode' in original && 'status' in original)) {
      const row = original as UfaReconciliationResult
      push('规则', row.ruleCode)
      push('左值', row.leftValue)
      push('右值', row.rightValue)
      push('公式', row.formula, 'recon-formula')
      push('差值', row.diffValue, 'recon-diff')
    } else if ('currentValue' in original || 'previousValue' in original) {
      const row = original as CrossLike
      push('规则', row.ruleCode)
      push('左值', row.currentValue)
      push('右值', row.previousValue)
      push('公式', row.formula, 'recon-formula')
    }
  }

  return fields
}

export function parseDescriptionReconFields(description: string): ReconField[] {
  const fields: ReconField[] = []
  const parts = description.split('；')
  for (const part of parts) {
    if (part.startsWith('左值') || part.startsWith('右值')) {
      const combo = part.match(/左值\s*([^，,]+)[，,]\s*右值\s*(.+)/)
      if (combo) {
        fields.push({ label: '左值', value: combo[1].trim(), class: '' })
        fields.push({ label: '右值', value: combo[2].trim(), class: '' })
        continue
      }
      const [label, ...rest] = part.split(/\s+/)
      fields.push({ label, value: rest.join(' '), class: '' })
    } else if (part.startsWith('差值')) {
      fields.push({ label: '差值', value: part.replace(/^差值\s*/, ''), class: 'recon-diff' })
    } else if (part.startsWith('公式')) {
      fields.push({ label: '公式', value: part.replace(/^公式\s*/, ''), class: 'recon-formula' })
    } else if (/^UFA-[\w-]+$/i.test(part.trim())) {
      fields.push({ label: '规则', value: part.trim(), class: '' })
    }
  }
  return fields
}

/** Short body text without repeating structured recon fields already shown below. */
export function findingSummaryText(finding: FindingReconSource): string {
  const desc = finding.description || ''
  if (!desc || desc === '暂无详情') return desc || '暂无详情'
  const stripped = desc
    .split('；')
    .filter((part) => {
      const p = part.trim()
      if (!p) return false
      if (p.startsWith('左值') || p.startsWith('右值') || p.startsWith('差值') || p.startsWith('公式')) {
        return false
      }
      if (/^UFA-[\w-]+$/i.test(p)) return false
      return true
    })
    .join('；')
    .trim()
  return stripped || desc
}

export function isReconFinding(finding: FindingReconSource): boolean {
  if (finding.clusteredRuleCodes && finding.clusteredRuleCodes.length > 0) return true
  if (finding.formula || finding.leftValue != null || finding.rightValue != null) return true
  const original = finding.original
  if (!original || typeof original !== 'object') return false
  if ('reportId' in original) {
    return isChannelUIssue(original as Issue)
  }
  return 'leftValue' in original || 'currentValue' in original || 'formula' in original
}
