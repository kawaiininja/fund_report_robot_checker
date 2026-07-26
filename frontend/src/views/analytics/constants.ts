/** 统计分析页模块 key（与 page_module_registry.module_key 对齐） */
export const ANALYTICS_PAGE_KEY = 'analytics'

export const ANALYTICS_MODULE_KEYS = [
  'hero',
  'kpi',
  'trend',
  'severity',
  'radar',
  'heatmap',
  'top_rules',
  'timeline',
  'cost',
] as const

export type AnalyticsModuleKey = (typeof ANALYTICS_MODULE_KEYS)[number]

export interface AnalyticsModuleMeta {
  key: AnalyticsModuleKey
  label: string
  icon: string
  sortOrder: number
}

/** 未拉到 DB 种子时的本地兜底（全部启用） */
export const FALLBACK_ANALYTICS_MODULES: AnalyticsModuleMeta[] = [
  { key: 'hero', label: '绩效总览', icon: '🤖', sortOrder: 10 },
  { key: 'kpi', label: 'KPI 指标', icon: '📊', sortOrder: 20 },
  { key: 'trend', label: '审核量趋势', icon: '📈', sortOrder: 30 },
  { key: 'severity', label: '问题严重度分布', icon: '📉', sortOrder: 40 },
  { key: 'radar', label: '能力雷达', icon: '🕸️', sortOrder: 50 },
  { key: 'heatmap', label: '处理节奏热力图', icon: '🔥', sortOrder: 60 },
  { key: 'top_rules', label: 'Top 规则排行', icon: '🏆', sortOrder: 70 },
  { key: 'timeline', label: '成长时间线', icon: '📅', sortOrder: 80 },
  { key: 'cost', label: '节省人工成本', icon: '💰', sortOrder: 90 },
]

export const WEEK_DAYS = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']

export const TREND_DAYS_MAP: Record<string, number> = { '7d': 7, '30d': 30, '90d': 90 }

export const DEFAULT_RADAR = [
  { label: '数值勾稽', value: 0 },
  { label: '文字审核', value: 0 },
  { label: '规则引擎', value: 0 },
  { label: '人工标注', value: 0 },
]
