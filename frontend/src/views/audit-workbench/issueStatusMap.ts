export function mapWorkbenchIssueStatus(status: string): string {
  if (status === '已采纳') return '已确认'
  if (status === '已拒绝') return '已驳回'
  return status
}
