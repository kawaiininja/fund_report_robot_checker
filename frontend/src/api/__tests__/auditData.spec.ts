import { describe, it, expect, vi, beforeEach } from 'vitest'
import {
  uploadAuditFiles,
  listAuditFields,
  clearAuditFields,
  downloadAuditExport,
} from '../auditData'
import client from '../client'

vi.mock('../client', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
    delete: vi.fn(),
  },
}))

describe('auditData', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  describe('uploadAuditFiles', () => {
    it('posts multipart form data to /reports/{id}/audit-files with 5-minute timeout', async () => {
      const file = new File(['content'], 'audit.docx', { type: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' })
      const response = {
        success: true,
        stored_files: 1,
        files: [],
        fields_persisted: 3,
        audit_recon: null,
        audit_recon_error: null,
      }
      vi.mocked(client.post).mockResolvedValueOnce({ data: response })

      const result = await uploadAuditFiles('report-1', [file])

      expect(client.post).toHaveBeenCalledTimes(1)
      expect(client.post).toHaveBeenCalledWith(
        '/reports/report-1/audit-files',
        expect.any(FormData),
        {
          headers: { 'Content-Type': 'multipart/form-data' },
          timeout: 300000,
        }
      )
      expect(result).toEqual(response)

      const formData = vi.mocked(client.post).mock.calls[0][1] as FormData
      expect(formData.get('files')).toBe(file)
    })
  })

  describe('listAuditFields', () => {
    it('gets fields from /reports/{id}/audit-fields', async () => {
      const response = {
        fields: [{ key: 'k1', raw_value: 'v1', numeric_value: 1 }],
        count: 1,
      }
      vi.mocked(client.get).mockResolvedValueOnce({ data: response })

      const result = await listAuditFields('report-1')

      expect(client.get).toHaveBeenCalledWith('/reports/report-1/audit-fields')
      expect(result).toEqual(response)
    })
  })

  describe('clearAuditFields', () => {
    it('deletes /reports/{id}/audit-fields and returns deletion stats', async () => {
      const response = { success: true, deleted: 5 }
      vi.mocked(client.delete).mockResolvedValueOnce({ data: response })

      const result = await clearAuditFields('report-1')

      expect(client.delete).toHaveBeenCalledWith('/reports/report-1/audit-fields')
      expect(result).toEqual(response)
    })
  })

  describe('downloadAuditExport', () => {
    let createObjectURL: ReturnType<typeof vi.fn>
    let revokeObjectURL: ReturnType<typeof vi.fn>
    let clickMock: ReturnType<typeof vi.fn>

    beforeEach(() => {
      createObjectURL = vi.fn().mockReturnValue('blob://mock')
      revokeObjectURL = vi.fn()
      ;(URL as any).createObjectURL = createObjectURL
      ;(URL as any).revokeObjectURL = revokeObjectURL

      clickMock = vi.fn()
      const anchor = document.createElement('a')
      ;(anchor as any).click = clickMock
      vi.spyOn(document, 'createElement').mockReturnValue(anchor as any)
    })

    it('downloads fields xlsx export', async () => {
      const blob = new Blob(['xlsx'])
      vi.mocked(client.get).mockResolvedValueOnce({
        data: blob,
        headers: { 'content-disposition': 'attachment; filename="audit_fields.xlsx"' },
      })

      await downloadAuditExport('report-1', 'fields')

      expect(client.get).toHaveBeenCalledWith('/reports/report-1/audit-fields/export?format=xlsx', {
        responseType: 'blob',
      })
    })

    it.each([
      ['raw', '原始表格'],
      ['selective', '选择性提取'],
      ['compress', '压缩汇总'],
    ] as const)('downloads %s stage export', async (kind, _label) => {
      const blob = new Blob(['xlsx'])
      vi.mocked(client.get).mockResolvedValueOnce({
        data: blob,
        headers: {},
      })

      await downloadAuditExport('report-1', kind)

      expect(client.get).toHaveBeenCalledWith(
        `/reports/report-1/audit-extract/export?stage=${kind}`,
        { responseType: 'blob' }
      )
    })
  })
})
