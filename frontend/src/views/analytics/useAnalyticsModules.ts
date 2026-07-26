import { computed, onMounted, ref } from 'vue'
import { listModules } from '@/api/pageConfig'
import { usePageConfig } from '@/composables/usePageConfig'
import {
  ANALYTICS_PAGE_KEY,
  FALLBACK_ANALYTICS_MODULES,
  type AnalyticsModuleKey,
  type AnalyticsModuleMeta,
} from './constants'
import { mapRegistryToAnalyticsModules, resolveVisibleModules } from './moduleVisibility'

/**
 * 统计分析页模块编排：
 * - 注册表 is_active + sort_order（Admin 页面配置）
 * - 用户隐藏偏好持久化到 _global.hiddenModules
 */
export function useAnalyticsModules() {
  const { loadPageStates, bindStateToConfig, isHydrating } = usePageConfig(ANALYTICS_PAGE_KEY)

  const registryModules = ref<AnalyticsModuleMeta[]>([...FALLBACK_ANALYTICS_MODULES])
  const hiddenModules = ref<string[]>([])
  const modulesReady = ref(false)
  const showModulePanel = ref(false)

  const visibleModules = computed(() =>
    resolveVisibleModules(registryModules.value, hiddenModules.value),
  )

  const visibleKeySet = computed(() => new Set(visibleModules.value.map((m) => m.key)))

  function isVisible(key: AnalyticsModuleKey): boolean {
    return visibleKeySet.value.has(key)
  }

  function toggleModule(key: AnalyticsModuleKey) {
    const idx = hiddenModules.value.indexOf(key)
    if (idx >= 0) {
      hiddenModules.value = hiddenModules.value.filter((k) => k !== key)
    } else {
      // hero 不允许全部关掉？允许，但至少保留一个模块
      const nextHidden = [...hiddenModules.value, key]
      const remaining = registryModules.value.filter((m) => !nextHidden.includes(m.key))
      if (remaining.length === 0) return
      hiddenModules.value = nextHidden
    }
  }

  async function initModules() {
    try {
      const res = await listModules({ pageKey: ANALYTICS_PAGE_KEY })
      registryModules.value = mapRegistryToAnalyticsModules(res.modules || [])
    } catch (e) {
      console.warn('加载统计分析模块失败，使用本地兜底', e)
      registryModules.value = [...FALLBACK_ANALYTICS_MODULES]
    }

    const globalHandler = bindStateToConfig('_global', { hiddenModules }, { delay: 600 })
    await loadPageStates({ _global: globalHandler })
    modulesReady.value = true
  }

  onMounted(() => {
    initModules()
  })

  return {
    registryModules,
    hiddenModules,
    visibleModules,
    modulesReady,
    isHydrating,
    showModulePanel,
    isVisible,
    toggleModule,
    initModules,
  }
}
