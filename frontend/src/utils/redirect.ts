export function sanitizeInternalRedirect(raw: unknown, fallback = '/dashboard'): string {
  if (typeof raw !== 'string' || !raw.startsWith('/') || raw.startsWith('//')) return fallback
  try {
    const decoded = decodeURIComponent(raw)
    if (!decoded.startsWith('/') || decoded.startsWith('//')) return fallback
    if (/[\u0000-\u001f\u007f\\]/.test(decoded)) return fallback
    const base = 'http://huaanwork.internal'
    const url = new URL(raw, base)
    if (url.origin !== base) return fallback
    if (!url.pathname.startsWith('/') || url.pathname.startsWith('//')) return fallback
    const lowerPath = url.pathname.toLowerCase()
    if (lowerPath === '/login' || lowerPath.startsWith('/login/')) return fallback
    return `${url.pathname}${url.search}${url.hash}`
  } catch {
    return fallback
  }
}
