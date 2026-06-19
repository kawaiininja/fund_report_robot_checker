/**
 * 快捷分页 composable
 * 统一封装 9 个连续页码按钮 + 可点击省略号的分页逻辑，
 * 供 ReportsView / DocsView / AdminView 等列表页复用。
 */
import { computed, type Ref } from 'vue'

export const QUICK_PAGE_MAX_BTNS = 9

export function useQuickPagination(opts: {
  total: Ref<number>
  currentPage: Ref<number>
  pageSize: Ref<number> | number
  loading?: Ref<boolean>
  onLoad: (page: number) => void
}) {
  const { total, currentPage, onLoad } = opts
  const loading = opts.loading
  const pageSizeRef = typeof opts.pageSize === 'number' ? { value: opts.pageSize } as Ref<number> : opts.pageSize

  const totalPages = computed(() => Math.ceil(total.value / pageSizeRef.value) || 1)

  const pageNumbers = computed<(number | string)[]>(() => {
    const tp = totalPages.value
    const cur = currentPage.value
    const maxBtns = QUICK_PAGE_MAX_BTNS

    if (tp <= maxBtns) {
      return Array.from({ length: tp }, (_, i) => i + 1)
    }

    const half = Math.floor(maxBtns / 2)
    let start = cur - half
    let end = start + maxBtns - 1
    if (start < 1) {
      start = 1
      end = maxBtns
    } else if (end > tp) {
      end = tp
      start = tp - maxBtns + 1
    }

    const pages: (number | string)[] = []
    if (start > 1) pages.push('prev-gap')
    for (let i = start; i <= end; i++) pages.push(i)
    if (end < tp) pages.push('next-gap')
    return pages
  })

  function goToPage(p: number) {
    if (p < 1 || p > totalPages.value || p === currentPage.value) return
    if (loading?.value) return
    currentPage.value = p
    onLoad(p)
  }

  function handleGap(type: 'prev-gap' | 'next-gap') {
    if (loading?.value) return
    const target = type === 'prev-gap'
      ? currentPage.value - QUICK_PAGE_MAX_BTNS
      : currentPage.value + QUICK_PAGE_MAX_BTNS
    goToPage(Math.max(1, Math.min(totalPages.value, target)))
  }

  return { totalPages, pageNumbers, goToPage, handleGap }
}
