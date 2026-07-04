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

/**
 * 当 nodeId 精确匹配失败时，用 sectionTitle 文本在容器中搜索，
 * 返回包含该文本的最近的 data-node-id 元素。
 * 用于规则引擎 section 编号与正文 HTML 编号不一致的场景。
 */
function findHighlightTargetByText(container: HTMLElement | null | undefined, sectionTitle: string | undefined): Element | null {
  if (!container || !sectionTitle) return null
  // 去掉 sectionTitle 中的章节编号前缀（如 "§10 重大事件揭示" → "重大事件"）
  const searchText = sectionTitle.replace(/^[§\d.\s]+/, '').trim()
  if (!searchText || searchText.length < 2) return null

  const allNodes = container.querySelectorAll('[data-node-id]')
  for (const node of allNodes) {
    const text = node.textContent || ''
    if (text.includes(searchText)) {
      return node
    }
  }
  // 宽松匹配：取 searchText 前4个字符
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

export function focusIssueHighlight(
  container: HTMLElement | null | undefined,
  issue: any,
  fallbackNodeId?: string,
): boolean {
  const highlightPos = getIssueHighlightPos(issue)
  const nodeId = highlightPos?.nodeId || fallbackNodeId || ''
  if (!nodeId) return false
  const target = findHighlightTarget(container, nodeId)
  if (!target) return false
  scrollToHighlightTarget(container, target)
  flashIssueTarget(target)
  return true
}
