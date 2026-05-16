import client from './client'

export function getExtractionProfiles(params?: {
  doc_type?: string
  enabled_only?: boolean
}) {
  return client.get('/extraction-profiles', { params })
}

export function getExtractionProfile(profileId: string) {
  return client.get(`/extraction-profiles/${profileId}`)
}

export function createExtractionProfile(data: any) {
  return client.post('/extraction-profiles', data)
}

export function updateExtractionProfile(profileId: string, data: any) {
  return client.patch(`/extraction-profiles/${profileId}`, data)
}

export function deleteExtractionProfile(profileId: string) {
  return client.delete(`/extraction-profiles/${profileId}`)
}
