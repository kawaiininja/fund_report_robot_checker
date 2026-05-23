import client from './client'

export function triggerScan() {
  return client.post('/scan-tasks/trigger')
}

export function getScanLogs(params?: {
  status?: string
  doc_type?: string
  page?: number
  page_size?: number
}) {
  return client.get('/scan-tasks/logs', { params })
}

export function updateScanClassification(logId: string, docType: string) {
  return client.patch(`/scan-tasks/${logId}/classify`, { doc_type: docType })
}

export function retryScanLog(logId: string) {
  return client.post(`/scan-tasks/${logId}/retry`)
}
