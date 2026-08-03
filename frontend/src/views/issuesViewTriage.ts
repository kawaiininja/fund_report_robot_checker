/** 问题中心 · 问机器人排查（通道 L 大模型能力） */
export const TRIAGE_SUPPORTED_SOURCES = ['rule', 'data_validator'] as const

export function isTriageSupported(issueSource: string | null | undefined): boolean {
  return !!issueSource && (TRIAGE_SUPPORTED_SOURCES as readonly string[]).includes(issueSource)
}

export function buildTriageMessage(issueTitle: string): string {
  return `排查一下这个问题：${issueTitle}`
}
