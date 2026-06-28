export interface IssuePresentationInput {
  issueSource?: string | null
  elementType?: string | null
  title?: string
  ruleId?: string | null
}

const SOURCE_LABELS: Record<string, string> = {
  data_validator: 'Channel U · 数据稽核',
  rule: '规则引擎',
  ai_audit: 'AI 审核',
  manual: '人工录入',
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
