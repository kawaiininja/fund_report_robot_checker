import { describe, it, expect, vi, beforeEach } from 'vitest'
import {
  listModules,
  listStates,
  getState,
  putState,
  patchState,
  extractConflictError
} from '../pageConfig'
import client from '../client'

vi.mock('../client', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    put: vi.fn(),
    patch: vi.fn(),
    delete: vi.fn()
  }
}))

describe('pageConfig API', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  describe('extractConflictError', () => {
    it('should extract error when status is 409 and code is VERSION_CONFLICT', () => {
      const error = {
        response: {
          status: 409,
          data: {
            detail: {
              code: 'VERSION_CONFLICT',
              message: 'Conflict',
              current_version: 5,
              your_version: 4
            }
          }
        }
      }
      const extracted = extractConflictError(error)
      expect(extracted).not.toBeNull()
      expect(extracted?.currentVersion).toBe(5)
      expect(extracted?.yourVersion).toBe(4)
    })

    it('should return null for other errors', () => {
      const error = { response: { status: 400, data: { detail: 'Bad request' } } }
      expect(extractConflictError(error)).toBeNull()
    })
  })

  describe('API endpoints', () => {
    it('listModules calls GET /page-config/modules and maps result', async () => {
      vi.mocked(client.get).mockResolvedValueOnce({
        data: {
          page_key: 'test',
          modules: [
            {
              id: '123',
              page_key: 'test',
              module_key: 'mod1',
              display_name: 'Mod 1',
              is_active: true
            }
          ]
        }
      })
      const result = await listModules({ pageKey: 'test' })
      expect(client.get).toHaveBeenCalledWith('/page-config/modules', { params: { page_key: 'test', include_inactive: false } })
      expect(result.pageKey).toBe('test')
      expect(result.modules.length).toBe(1)
      expect(result.modules[0].pageKey).toBe('test')
      expect(result.modules[0].moduleKey).toBe('mod1')
      expect(result.modules[0].displayName).toBe('Mod 1')
      expect(result.modules[0].isActive).toBe(true)
    })

    it('putState calls PUT /page-config/state/:moduleKey', async () => {
      vi.mocked(client.put).mockResolvedValueOnce({
        data: { id: 's1', page_key: 'test', module_key: 'mod1', state_data: { a: 1 }, version: 1 }
      })
      const result = await putState('mod1', { stateData: { a: 1 }, version: 1, changeType: 'explicit' }, 'test')
      expect(client.put).toHaveBeenCalledWith('/page-config/state/mod1', {
        state_data: { a: 1 },
        version: 1,
        change_type: 'explicit'
      }, { params: { page_key: 'test' } })
      expect(result.pageKey).toBe('test')
      expect(result.stateData).toEqual({ a: 1 })
    })

    it('patchState calls PATCH /page-config/state/:moduleKey', async () => {
      vi.mocked(client.patch).mockResolvedValueOnce({
        data: { id: 's1', page_key: 'test', module_key: 'mod1', state_data: { b: 2 }, version: 1 }
      })
      const result = await patchState('mod1', { stateData: { b: 2 }, version: 1 }, 'test')
      expect(client.patch).toHaveBeenCalledWith('/page-config/state/mod1', {
        state_data: { b: 2 },
        version: 1,
        change_type: 'explicit'
      }, { params: { page_key: 'test' } })
      expect(result.stateData).toEqual({ b: 2 })
    })
  })
})
