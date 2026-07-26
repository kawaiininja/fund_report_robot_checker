/** 钩稽项左侧数据项定位的纯辅助函数。 */

export function nextLeftItemIndex(current: number, length: number, dir: 1 | -1): number {
  if (length <= 1) return 0
  return (current + dir + length) % length
}

export function shortUfaKey(ufaKey: string, maxLen = 16): string {
  let parts = (ufaKey || '').split('_').filter(Boolean)
  // 剥离末尾连续的 _subN 段，避免把 sub_table 后缀误判为期间
  while (parts.length > 0 && /^sub\d+$/i.test(parts[parts.length - 1])) {
    parts = parts.slice(0, -1)
  }
  // UFA：表名[_份额]_项目_期间，项目段为倒数第 2 段
  const text = parts.length >= 2 ? parts[parts.length - 2] : (parts[0] || ufaKey || '')
  return text.length > maxLen ? `${text.slice(0, maxLen - 1)}…` : text
}
