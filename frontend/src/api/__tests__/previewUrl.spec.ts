import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'

describe('preview blob url helpers', () => {
  beforeEach(() => {
    vi.resetModules()
    vi.stubGlobal('localStorage', {
      getItem: vi.fn(() => 'SECRET_JWT'),
      setItem: vi.fn(),
      removeItem: vi.fn(),
    })
    vi.stubGlobal(
      'fetch',
      vi.fn(() =>
        Promise.resolve({
          ok: true,
          blob: () => Promise.resolve(new Blob(['pdf'], { type: 'application/pdf' })),
        }),
      ),
    )
    vi.spyOn(URL, 'createObjectURL').mockReturnValue('blob:preview-object-url')
    vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {})
  })

  afterEach(() => {
    vi.unstubAllGlobals()
    vi.restoreAllMocks()
  })

  it('issue preview does not embed access token in query string', async () => {
    const mod = await import('../issueLibrary')
    expect(() => mod.getIssuePreviewUrl('doc.pdf')).toThrow()
    expect(typeof mod.getIssuePreviewBlobUrl).toBe('function')

    const blobUrl = await mod.getIssuePreviewBlobUrl('doc.pdf')
    expect(blobUrl).toBe('blob:preview-object-url')
    expect(String(fetch)).not.toContain('SECRET')
    const [url, init] = (fetch as ReturnType<typeof vi.fn>).mock.calls[0]
    expect(url).toBe('/api/issue-library/doc.pdf/preview')
    expect(url).not.toContain('SECRET_JWT')
    expect(url).not.toContain('?t=')
    expect(init.headers.Authorization).toBe('Bearer SECRET_JWT')
  })

  it('report template preview does not embed access token in query string', async () => {
    const mod = await import('../reportTemplate')
    expect(() => mod.getPreviewUrl('tpl.pdf')).toThrow()
    expect(typeof mod.getReportTemplatePreviewBlobUrl).toBe('function')

    const blobUrl = await mod.getReportTemplatePreviewBlobUrl('tpl.pdf')
    expect(blobUrl).toBe('blob:preview-object-url')
    const [url, init] = (fetch as ReturnType<typeof vi.fn>).mock.calls[0]
    expect(url).toBe('/api/report-templates/tpl.pdf/preview')
    expect(url).not.toContain('SECRET_JWT')
    expect(url).not.toContain('?t=')
    expect(init.headers.Authorization).toBe('Bearer SECRET_JWT')
  })
})
