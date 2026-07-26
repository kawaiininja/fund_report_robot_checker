/** 钩稽项左侧数据项定位的纯辅助函数。 */

export function nextLeftItemIndex(current: number, length: number, dir: 1 | -1): number {
  if (length <= 1) return 0
  return (current + dir + length) % length
}

export function shortUfaKey(ufaKey: string, maxLen = 16): string {
  const parts = (ufaKey || '').split('_').filter(Boolean)
  // UFA 四段式：表名_项目_期间[_份额]，取项目段（倒数第 2 段）
  const text = parts.length >= 2 ? parts[parts.length - 2] : (parts[0] || ufaKey || '')
  return text.length > maxLen ? `${text.slice(0, maxLen - 1)}…` : text
}
