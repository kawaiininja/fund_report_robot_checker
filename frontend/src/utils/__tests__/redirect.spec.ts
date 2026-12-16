import { describe, it, expect } from 'vitest'
import { sanitizeInternalRedirect } from '../redirect'

describe('sanitizeInternalRedirect', () => {
  it.each([
    ['/audit/r1?issueId=i1', '/audit/r1?issueId=i1'],
    ['https://evil.com', '/dashboard'],
    ['//evil.com', '/dashboard'],
    ['/\\evil.com', '/dashboard'],
    ['/%5cevil.com', '/dashboard'],
    ['/a/..//evil.com', '/dashboard'],
    ['/%2e%2e//evil.com', '/dashboard'],
    ['/login?redirect=/audit/r1', '/dashboard'],
    ['/login/', '/dashboard'],
    ['/LOGIN', '/dashboard'],
    ['/Login/sub', '/dashboard'],
    [['/audit/r1', '/audit/r2'], '/dashboard'],
  ])('maps %j safely', (input, expected) => {
    expect(sanitizeInternalRedirect(input)).toBe(expected)
  })
})
