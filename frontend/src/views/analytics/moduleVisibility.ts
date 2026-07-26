import type { PageModule } from '@/api/pageConfig'
import {
  ANALYTICS_MODULE_KEYS,
  FALLBACK_ANALYTICS_MODULES,
  type AnalyticsModuleKey,
  type AnalyticsModuleMeta,
} from './constants'

/** 将注册表模块转为页面元数据（仅保留已知 analytics key） */
export function mapRegistryToAnalyticsModules(modules: PageModule[]): AnalyticsModuleMeta[] {
  const known = new Set<string>(ANALYTICS_MODULE_KEYS)
  const mapped = modules
    .filter((m) => m.isActive && known.has(m.moduleKey) && m.moduleKey !== '_global')
    .map((m) => ({
      key: m.moduleKey as AnalyticsModuleKey,
      label: m.displayName,
      icon: m.icon || '📌',
      sortOrder: m.sortOrder,
    }))
    .sort((a, b) => a.sortOrder - b.sortOrder)

  return mapped.length > 0 ? mapped : [...FALLBACK_ANALYTICS_MODULES]
}

/** 应用用户隐藏偏好后的可见模块列表（保持 sortOrder） */
export function resolveVisibleModules(
  allModules: AnalyticsModuleMeta[],
  hiddenKeys: string[],
): AnalyticsModuleMeta[] {
  const hidden = new Set(hiddenKeys)
  return allModules.filter((m) => !hidden.has(m.key))
}

export function isModuleVisible(
  key: AnalyticsModuleKey,
  visibleKeys: Set<string> | AnalyticsModuleKey[],
): boolean {
  if (Array.isArray(visibleKeys)) {
    return visibleKeys.includes(key)
  }
  return visibleKeys.has(key)
}
