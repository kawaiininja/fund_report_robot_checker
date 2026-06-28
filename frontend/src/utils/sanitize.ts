import DOMPurify from 'dompurify'

type DomPurifyConfig = NonNullable<Parameters<typeof DOMPurify.sanitize>[1]>

const RICH_TEXT_CONFIG: DomPurifyConfig = {
  ALLOWED_TAGS: [
    'a', 'b', 'i', 'em', 'strong', 'u', 's', 'small', 'mark', 'sub', 'sup',
    'p', 'div', 'span', 'br', 'hr',
    'h1', 'h2', 'h3', 'h4', 'h5', 'h6',
    'ul', 'ol', 'li', 'dl', 'dt', 'dd',
    'table', 'thead', 'tbody', 'tfoot', 'tr', 'td', 'th',
    'blockquote', 'code', 'pre',
    'section'
  ],
  ALLOWED_ATTR: ['class', 'id', 'data-section', 'data-paragraph', 'data-issue-id', 'data-issue-ids', 'data-node-id', 'href', 'title', 'target', 'rel', 'colspan', 'rowspan'],
  ALLOWED_URI_REGEXP: /^(?:(?:https?|mailto):|[^a-z]|[a-z+.\-]+(?:[^a-z+.\-:]|$))/i,
  KEEP_CONTENT: true,
  RETURN_TRUSTED_TYPE: false,
  USE_PROFILES: { html: true }
}

const CHAT_TEXT_CONFIG: DomPurifyConfig = {
  ALLOWED_TAGS: ['b', 'i', 'em', 'strong', 'u', 'br', 'p', 'span', 'div', 'code', 'pre', 'mark'],
  ALLOWED_ATTR: ['class'],
  KEEP_CONTENT: true,
  USE_PROFILES: { html: true }
}

export function sanitizeReportHtml(input: string): string {
  if (!input) return ''
  return String(DOMPurify.sanitize(input, RICH_TEXT_CONFIG))
}

export function sanitizeChatHtml(input: string): string {
  if (!input) return ''
  return String(DOMPurify.sanitize(input, CHAT_TEXT_CONFIG))
}
