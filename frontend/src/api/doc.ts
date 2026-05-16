import client from './client'

export function getDocs(params?: {
  page?: number
  page_size?: number
  keyword?: string
  doc_type?: string
  status?: string
}) {
  return client.get('/docs', { params })
}

export function getDoc(docId: string) {
  return client.get(`/docs/${docId}`)
}

export function uploadDoc(formData: FormData) {
  return client.post('/docs/upload', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
}

export function deleteDoc(docId: string) {
  return client.delete(`/docs/${docId}`)
}

export function getDocVersions(docId: string) {
  return client.get(`/docs/${docId}/versions`)
}
