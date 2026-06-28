export interface IssueHighlightPos {
  type: string
  nodeId: string
  pageNumber?: number
  startOffset?: number
  endOffset?: number
}

export function getIssueHighlightPos(issue: any): IssueHighlightPos | null {
  return issue?.highlightPos || issue?.highlight_pos || null
}

export function findHighlightTarget(container: ParentNode | null | undefined, nodeId: string): Element | null {
  if (!container || !nodeId) return null
  return container.querySelector(`[data-node-id="${nodeId}"]`)
}

export function flashIssueTarget(el: Element) {
  const highlights = el.querySelectorAll('.highlight-danger, .highlight-warning, .highlight-info')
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
