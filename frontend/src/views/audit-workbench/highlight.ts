export interface IssueHighlightPos {
  type: string
  nodeId: string
  pageNumber?: number
  startOffset?: number
  endOffset?: number
}

export function normalizeHighlightPos(pos: IssueHighlightPos | null | undefined): IssueHighlightPos | null {
  if (!pos) return null
  const nodeId = pos.nodeId || (pos as { node_id?: string }).node_id || ''
  if (!nodeId) return null
  return {
    ...pos,
    nodeId,
    type: pos.type || 'text',
  }
}

export function getIssueHighlightPos(issue: any): IssueHighlightPos | null {
  return normalizeHighlightPos(issue?.highlightPos || issue?.highlight_pos || null)
}

export function findHighlightTarget(container: ParentNode | null | undefined, nodeId: string): Element | null {
  if (!container || !nodeId) return null
  return container.querySelector(`[data-node-id="${nodeId}"]`)
}



export function scrollToHighlightTarget(container: HTMLElement | null | undefined, target: Element, offset = 80) {
  if (!container) return
  const containerRect = container.getBoundingClientRect()
  const targetRect = target.getBoundingClientRect()
  const top = targetRect.top - containerRect.top + container.scrollTop - offset
  container.scrollTo({ top: Math.max(0, top), behavior: 'smooth' })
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

export function focusIssueHighlight(
  container: HTMLElement | null | undefined,
  issue: any,
  fallbackNodeId?: string,
): boolean {
  const highlightPos = getIssueHighlightPos(issue)
  const nodeId = highlightPos?.nodeId || fallbackNodeId || ''

  let target: Element | null = null
  if (nodeId) {
    target = findHighlightTarget(container, nodeId)
  }

  if (!target && issue?.sectionTitle) {
    target = findHighlightTargetByText(container, issue.sectionTitle)
  }

  if (!target) return false

  scrollToHighlightTarget(container, target)
  flashIssueTarget(target)
  return true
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

