import client from './client'

export function globalSearch(q: string, limit: number = 10) {
  return client.get('/search', { params: { q, limit } })
}
