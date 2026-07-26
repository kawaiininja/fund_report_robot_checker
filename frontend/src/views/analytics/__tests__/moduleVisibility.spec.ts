import { describe, expect, it } from 'vitest'
import type { PageModule } from '@/api/pageConfig'
import { FALLBACK_ANALYTICS_MODULES } from '../constants'
import {
  mapRegistryToAnalyticsModules,
  resolveVisibleModules,
} from '../moduleVisibility'

function mod(partial: Partial<PageModule> & { moduleKey: string }): PageModule {
  return {
    id: partial.id || partial.moduleKey,
    pageKey: 'analytics',
    moduleKey: partial.moduleKey,
    parentKey: null,
    displayName: partial.displayName || partial.moduleKey,
    icon: partial.icon || '📌',
    ruleKind: null,
    sortOrder: partial.sortOrder ?? 10,
    isActive: partial.isActive ?? true,
    configSchema: null,
    schemaVersion: 1,
    meta: null,
    version: 1,
    createdAt: null,
    updatedAt: null,
  }
}

describe('analytics moduleVisibility', () => {
  it('falls back when registry empty', () => {
    expect(mapRegistryToAnalyticsModules([])).toEqual(FALLBACK_ANALYTICS_MODULES)
  })

  it('keeps active known modules sorted', () => {
    const mapped = mapRegistryToAnalyticsModules([
      mod({ moduleKey: 'kpi', displayName: 'KPI', sortOrder: 20 }),
      mod({ moduleKey: 'hero', displayName: 'Hero', sortOrder: 10 }),
      mod({ moduleKey: 'cost', displayName: 'Cost', sortOrder: 90, isActive: false }),
      mod({ moduleKey: '_global', displayName: 'Global', sortOrder: 0 }),
      mod({ moduleKey: 'unknown', displayName: 'X', sortOrder: 1 }),
    ])
    expect(mapped.map((m) => m.key)).toEqual(['hero', 'kpi'])
  })

  it('hides modules by preference', () => {
    const visible = resolveVisibleModules(FALLBACK_ANALYTICS_MODULES, ['heatmap', 'cost'])
    expect(visible.some((m) => m.key === 'heatmap')).toBe(false)
    expect(visible.some((m) => m.key === 'kpi')).toBe(true)
  })
})
