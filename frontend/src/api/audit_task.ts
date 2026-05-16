import client from './client'

export function getAuditTasks(params?: {
  task_type?: string
  status?: string
  doc_type?: string
  page?: number
  page_size?: number
}) {
  return client.get('/audit-tasks', { params })
}

export function getAuditTask(taskId: string) {
  return client.get(`/audit-tasks/${taskId}`)
}

export function getTaskContent(taskId: string) {
  return client.get(`/audit-tasks/${taskId}/content`)
}

export function getTaskIssues(
  taskId: string,
  params?: {
    source?: string
    element_type?: string
    status?: string
  }
) {
  return client.get(`/audit-tasks/${taskId}/issues`, { params })
}
