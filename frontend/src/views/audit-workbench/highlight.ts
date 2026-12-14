import type { IssueHighlightPos } from '@/api/report'

export type HighlightFocusReason =
  | 'issue-not-found'
  | 'no-anchor'
  | 'quote-not-found'
  | 'superseded'

export interface HighlightFocusResult {
  ok: boolean
  containerFocused: boolean
  reason?: HighlightFocusReason
  target: Element | null
  marks: HTMLElement[]
}

interface RawHighlightPos extends Partial<IssueHighlightPos> {
  node_id?: string
  start_offset?: unknown
  end_offset?: unknown
  external_key?: unknown
}

function normalizeOffset(value: unknown): number | undefined {
  if (typeof value === 'number' && Number.isFinite(value)) return value
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value)
    if (Number.isFinite(parsed)) return parsed
  }
  return undefined
}

export function normalizeHighlightPos(pos: IssueHighlightPos | null | undefined): IssueHighlightPos | null {
  if (!pos) return null
  const raw = pos as RawHighlightPos
  const nodeId = pos.nodeId || raw.node_id || ''
  const quote = typeof pos.quote === 'string' ? pos.quote : undefined
  if (!nodeId && !quote) return null

  const normalized: IssueHighlightPos = {
    ...pos,
    type: pos.type || 'text',
    nodeId,
  }

  if (quote) normalized.quote = quote
  else delete normalized.quote

  const startOffset = normalizeOffset(pos.startOffset ?? raw.start_offset)
  if (startOffset !== undefined) normalized.startOffset = startOffset
  else delete normalized.startOffset

  const endOffset = normalizeOffset(pos.endOffset ?? raw.end_offset)
  if (endOffset !== undefined) normalized.endOffset = endOffset
  else delete normalized.endOffset

  const externalKeyRaw = pos.externalKey ?? raw.external_key
  if (typeof externalKeyRaw === 'string' && externalKeyRaw.length > 0) normalized.externalKey = externalKeyRaw
  else delete normalized.externalKey

  return normalized
}

export function getIssueHighlightPos(issue: any): IssueHighlightPos | null {
  return normalizeHighlightPos(issue?.highlightPos || issue?.highlight_pos || null)
}

export function findHighlightTarget(container: ParentNode | null | undefined, nodeId: string): Element | null {
  if (!container || !nodeId) return null
  const nodes = container.querySelectorAll('[data-node-id]')
  for (const node of nodes) {
    if (node.getAttribute('data-node-id') === nodeId) return node
  }
  return null
}

export function scrollToHighlightTarget(container: HTMLElement | null | undefined, target: Element, offset = 80) {
  if (!container) return
  const containerRect = container.getBoundingClientRect()
  const targetRect = target.getBoundingClientRect()
  const top = Math.max(0, targetRect.top - containerRect.top + container.scrollTop - offset)
  if (typeof container.scrollTo === 'function') {
    container.scrollTo({ top, behavior: 'smooth' })
  } else {
    container.scrollTop = top
  }
}

export function flashIssueTarget(el: Element) {
  const isTable = el.tagName === 'TABLE'
  const highlights = el.querySelectorAll('.highlight-danger, .highlight-warning, .highlight-info')

  if (isTable) {
    el.classList.remove('table-highlight-active', 'highlight-flash')
    void (el as HTMLElement).offsetWidth
    el.classList.add('table-highlight-active', 'highlight-flash')
    window.setTimeout(() => {
      el.classList.remove('table-highlight-active')
    }, 3200)
    return
  }

  if (highlights.length === 0) {
    el.classList.remove('highlight-flash')
    void (el as HTMLElement).offsetWidth
    el.classList.add('highlight-flash')
    return
  }

  highlights.forEach((h) => {
    h.classList.remove('highlight-flash')
    void (h as HTMLElement).offsetWidth
    h.classList.add('highlight-flash')
  })
}

function findHighlightTargetByText(container: HTMLElement | null | undefined, sectionTitle: string | undefined): Element | null {
  if (!container || !sectionTitle) return null
  const searchText = sectionTitle.replace(/^[§\d.\s]+/, '').trim()
  if (!searchText || searchText.length < 2) return null

  const allNodes = container.querySelectorAll('[data-node-id]')
  for (const node of allNodes) {
    const text = node.textContent || ''
    if (text.includes(searchText)) {
      return node
    }
  }
  // 宽松匹配
  const shortText = searchText.slice(0, 4)
  if (shortText.length >= 2) {
    for (const node of allNodes) {
      const text = node.textContent || ''
      if (text.includes(shortText)) {
        return node
      }
    }
  }
  return null
}

const QUOTE_MARK_CLASS = 'agent-quote-mark'
const BLOCK_TAGS = new Set(['P', 'DIV', 'H1', 'H2', 'H3', 'H4', 'H5', 'H6', 'LI', 'TR', 'TD', 'TH', 'SECTION', 'BLOCKQUOTE', 'TABLE'])
const SKIPPED_TAGS = new Set(['SCRIPT', 'STYLE', 'NOSCRIPT', 'TEXTAREA'])
const WHITESPACE_RE = /\s/u

interface IndexedChar {
  char: string
  node: Text
  offset: number
  virtual?: boolean
}

interface TextIndex {
  text: string
  chars: IndexedChar[]
}

function nearestBlockAncestor(node: Node, root: Element): Element | null {
  let el: Element | null = node.parentElement
  while (el) {
    if (BLOCK_TAGS.has(el.tagName)) return el
    if (el === root) return null
    el = el.parentElement
  }
  return null
}

function buildTextIndex(root: Element): TextIndex {
  const chars: IndexedChar[] = []
  let text = ''
  let hasPrev = false
  let prevBlock: Element | null = null
  let sawBr = false
  let pendingSpace = false

  const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
    acceptNode(node: Node): number {
      if (node.nodeType === Node.ELEMENT_NODE) {
        const el = node as Element
        if (SKIPPED_TAGS.has(el.tagName)) return NodeFilter.FILTER_REJECT
        if (el.classList.contains(QUOTE_MARK_CLASS)) return NodeFilter.FILTER_REJECT
        if (el.tagName === 'BR') return NodeFilter.FILTER_ACCEPT
        return NodeFilter.FILTER_SKIP
      }
      return NodeFilter.FILTER_ACCEPT
    },
  })

  let current: Node | null = walker.nextNode()
  while (current) {
    if (current.nodeType === Node.ELEMENT_NODE) {
      sawBr = true
      current = walker.nextNode()
      continue
    }

    const textNode = current as Text
    const block = nearestBlockAncestor(textNode, root)
    if (hasPrev && (block !== prevBlock || sawBr)) {
      pendingSpace = true
    }
    sawBr = false

    if (pendingSpace) {
      pendingSpace = false
      if (text.length > 0 && !WHITESPACE_RE.test(text[text.length - 1])) {
        text += ' '
        chars.push({ char: ' ', node: textNode, offset: 0, virtual: true })
      }
    }

    const value = textNode.data
    for (let i = 0; i < value.length; i += 1) {
      const ch = value[i]
      if (WHITESPACE_RE.test(ch)) {
        if (text.length > 0 && WHITESPACE_RE.test(text[text.length - 1])) continue
        text += ' '
        chars.push({ char: ' ', node: textNode, offset: i })
        continue
      }
      text += ch
      chars.push({ char: ch, node: textNode, offset: i })
    }

    if (value.length > 0) {
      hasPrev = true
      prevBlock = block
    }
    current = walker.nextNode()
  }

  return { text, chars }
}

function normalizeQuote(quote: string): string {
  return quote.replace(/\s+/gu, ' ').trim()
}

function collectQuoteStarts(text: string, needle: string): number[] {
  const starts: number[] = []
  if (!needle) return starts
  let from = 0
  while (from <= text.length) {
    const idx = text.indexOf(needle, from)
    if (idx === -1) break
    starts.push(idx)
    from = idx + 1
  }
  return starts
}

function pickQuoteStart(starts: number[], startOffset: number | undefined): number {
  if (starts.length === 0) return -1
  if (starts.length === 1 || typeof startOffset !== 'number' || !Number.isFinite(startOffset)) return starts[0]
  let best = starts[0]
  let bestDistance = Math.abs(best - startOffset)
  for (let i = 1; i < starts.length; i += 1) {
    const distance = Math.abs(starts[i] - startOffset)
    if (distance < bestDistance) {
      best = starts[i]
      bestDistance = distance
    }
  }
  return best
}

function wrapQuoteMarks(chars: IndexedChar[], normStart: number, normLength: number, issueId: unknown): HTMLElement[] {
  const ranges = new Map<Text, { start: number; end: number }>()
  const order: Text[] = []
  const limit = Math.min(chars.length, normStart + normLength)
  for (let i = normStart; i < limit; i += 1) {
    const indexed = chars[i]
    if (indexed.virtual) continue
    const existing = ranges.get(indexed.node)
    if (existing) {
      if (indexed.offset < existing.start) existing.start = indexed.offset
      if (indexed.offset + 1 > existing.end) existing.end = indexed.offset + 1
    } else {
      ranges.set(indexed.node, { start: indexed.offset, end: indexed.offset + 1 })
      order.push(indexed.node)
    }
  }

  const marks: HTMLElement[] = []
  // 按节点逆序切片，避免 splitText 影响尚未处理的节点
  for (const node of [...order].reverse()) {
    const range = ranges.get(node)
    if (!range) continue
    const length = node.data.length
    const start = Math.max(0, Math.min(range.start, length))
    const stop = Math.max(start, Math.min(range.end, length))
    if (stop <= start) continue
    let textNode: Text = node
    if (start > 0) textNode = node.splitText(start)
    if (stop - start < textNode.data.length) textNode.splitText(stop - start)
    const parent = textNode.parentNode
    if (!parent) continue
    const mark = document.createElement('mark')
    mark.className = QUOTE_MARK_CLASS
    if (issueId != null) mark.setAttribute('data-issue-ids', String(issueId))
    parent.insertBefore(mark, textNode)
    mark.appendChild(textNode)
    marks.push(mark)
  }
  marks.reverse()
  return marks
}

function highlightQuoteInElement(
  root: Element,
  quote: string,
  startOffset: number | undefined,
  issueId: unknown,
): HTMLElement[] {
  const needle = normalizeQuote(quote)
  if (!needle) return []
  const index = buildTextIndex(root)
  if (!index.text) return []
  const starts = collectQuoteStarts(index.text, needle)
  const normStart = pickQuoteStart(starts, startOffset)
  if (normStart < 0) return []
  return wrapQuoteMarks(index.chars, normStart, needle.length, issueId)
}

export function clearIssueHighlights(container: ParentNode | null | undefined) {
  if (!container) return
  const marks = Array.from(container.querySelectorAll(`mark.${QUOTE_MARK_CLASS}`))
  const parents = new Set<Node>()
  for (const mark of marks) {
    const parent = mark.parentNode
    if (!parent) continue
    while (mark.firstChild) {
      parent.insertBefore(mark.firstChild, mark)
    }
    parent.removeChild(mark)
    parents.add(parent)
  }
  parents.forEach((parent) => parent.normalize())
}

function addAnchorCandidate(candidates: string[], id: unknown) {
  if (typeof id !== 'string') return
  const trimmed = id.trim()
  if (!trimmed) return
  if (!candidates.includes(trimmed)) candidates.push(trimmed)
  // .pN 段落 ID 追加所属章节 ID
  const sectionId = trimmed.replace(/\.p\d+$/i, '')
  if (sectionId !== trimmed && sectionId && !candidates.includes(sectionId)) candidates.push(sectionId)
}

function resolveFocusTarget(
  container: HTMLElement,
  issue: any,
  highlightPos: IssueHighlightPos | null,
  fallbackNodeId?: string,
): Element | null {
  const candidates: string[] = []
  addAnchorCandidate(candidates, highlightPos?.nodeId)
  addAnchorCandidate(candidates, issue?.section)
  addAnchorCandidate(candidates, fallbackNodeId)
  for (const nodeId of candidates) {
    const target = findHighlightTarget(container, nodeId)
    if (target) return target
  }
  if (issue?.sectionTitle) {
    return findHighlightTargetByText(container, issue.sectionTitle)
  }
  return null
}

export function focusIssueHighlight(
  container: HTMLElement | null | undefined,
  issue: any,
  fallbackNodeId?: string,
): HighlightFocusResult {
  if (!container) {
    return { ok: false, containerFocused: false, reason: 'no-anchor', target: null, marks: [] }
  }
  clearIssueHighlights(container)

  const highlightPos = getIssueHighlightPos(issue)
  const target = resolveFocusTarget(container, issue, highlightPos, fallbackNodeId)
  if (!target) {
    return { ok: false, containerFocused: false, reason: 'no-anchor', target: null, marks: [] }
  }

  const quote = typeof highlightPos?.quote === 'string' ? highlightPos.quote : ''
  if (!quote.trim()) {
    scrollToHighlightTarget(container, target)
    flashIssueTarget(target)
    return { ok: true, containerFocused: true, target, marks: [] }
  }

  const marks = highlightQuoteInElement(target, quote, highlightPos?.startOffset, issue?.id)
  if (marks.length === 0) {
    scrollToHighlightTarget(container, target)
    flashIssueTarget(target)
    return { ok: false, containerFocused: true, reason: 'quote-not-found', target, marks: [] }
  }

  scrollToHighlightTarget(container, marks[0])
  return { ok: true, containerFocused: true, target, marks }
}

export function findTableCell(
  container: ParentNode | null | undefined,
  tableIndex: number | null,
  row: number | null,
  col: number | null,
): Element | null {
  if (!container || tableIndex == null || row == null || col == null) return null
  const table = container.querySelector(`[data-node-id="table_${tableIndex}"]`)
  if (!table) return null
  const tr = table.querySelectorAll('tr')[row]
  if (!tr) return null
  return tr.querySelectorAll('td, th')[col] ?? null
}

function findCellByText(container: ParentNode, cellText: string): Element | null {
  const needle = cellText.trim()
  if (!needle) return null
  const cells = container.querySelectorAll('td, th')
  for (const cell of cells) {
    if ((cell.textContent || '').trim() === needle) return cell
  }
  for (const cell of cells) {
    if ((cell.textContent || '').includes(needle)) return cell
  }
  return null
}

export function focusReconLeftItem(
  container: HTMLElement | null | undefined,
  item: { tableIndex: number | null; row: number | null; col: number | null; cellText: string },
): boolean {
  if (!container) return false
  let target = findTableCell(container, item.tableIndex, item.row, item.col)
  if (!target && item.cellText) {
    target = findCellByText(container, item.cellText)
  }
  if (!target) return false
  scrollToHighlightTarget(container, target)
  flashIssueTarget(target)
  return true
}
