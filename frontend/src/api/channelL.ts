/**
 * Channel L 技能治理 API 客户端
 * 后端全链路 snake_case（见 backend/app/schemas/channel_l.py）；
 * snake_case → camelCase 映射仅在本文件进行（mapSkill / mapSkillVersion / mapRun）。
 */
import client from './client'

// ---- 后端原始形状（snake_case） ----

export interface ChannelLSkillRaw {
  // SkillOut 主键字段为 id；机器人 SSE 事件等来源使用 skill_id，两者皆兼容
  id?: string
  skill_id?: string
  slug?: string
  name?: string
  description?: string
  mode?: string
  status?: string
  published_version_id?: string | null
  created_at?: string | null
  updated_at?: string | null
}

export interface ChannelLSkillVersionRaw {
  id?: string
  version_id?: string
  skill_id?: string
  version?: number
  state?: string
  title?: string
  changelog?: string | null
  published_at?: string | null
  created_at?: string | null
}

export interface ChannelLRunRaw {
  run_id?: string
  status?: string
  skill_id?: string
  skill_version_id?: string
  mode?: string
  report_id?: string
  trigger?: string
  progress?: Record<string, unknown> | null
  result_summary?: Record<string, unknown> | null
  error_message?: string | null
  attempt_count?: number
  created_by?: string | null
  created_at?: string | null
  started_at?: string | null
  finished_at?: string | null
}

// ---- UI 使用形状（camelCase） ----

export interface ChannelLSkill {
  skillId: string
  slug: string
  name: string
  description: string
  mode: string
  status: string
  publishedVersionId: string | null
  createdAt: string | null
  updatedAt: string | null
}

export interface ChannelLSkillVersion {
  versionId: string
  skillId: string
  version: number
  state: string
  title: string
  changelog: string | null
  publishedAt: string | null
  createdAt: string | null
}

export interface ChannelLRun {
  runId: string
  status: string
  skillId: string
  skillVersionId: string
  mode: string
  reportId: string
  trigger: string
  progress: Record<string, unknown> | null
  resultSummary: Record<string, unknown> | null
  errorMessage: string | null
  attemptCount: number
  createdBy: string | null
  createdAt: string | null
  startedAt: string | null
  finishedAt: string | null
}

// ---- 映射 ----

export function mapSkill(raw: ChannelLSkillRaw): ChannelLSkill {
  return {
    skillId: raw.skill_id ?? raw.id ?? '',
    slug: raw.slug ?? '',
    name: raw.name ?? '',
    description: raw.description ?? '',
    mode: raw.mode ?? '',
    status: raw.status ?? '',
    publishedVersionId: raw.published_version_id ?? null,
    createdAt: raw.created_at ?? null,
    updatedAt: raw.updated_at ?? null,
  }
}

export function mapSkillVersion(raw: ChannelLSkillVersionRaw): ChannelLSkillVersion {
  return {
    versionId: raw.version_id ?? raw.id ?? '',
    skillId: raw.skill_id ?? '',
    version: raw.version ?? 0,
    state: raw.state ?? '',
    title: raw.title ?? '',
    changelog: raw.changelog ?? null,
    publishedAt: raw.published_at ?? null,
    createdAt: raw.created_at ?? null,
  }
}

export function mapRun(raw: ChannelLRunRaw): ChannelLRun {
  return {
    runId: raw.run_id ?? '',
    status: raw.status ?? '',
    skillId: raw.skill_id ?? '',
    skillVersionId: raw.skill_version_id ?? '',
    mode: raw.mode ?? '',
    reportId: raw.report_id ?? '',
    trigger: raw.trigger ?? '',
    progress: raw.progress ?? null,
    resultSummary: raw.result_summary ?? null,
    errorMessage: raw.error_message ?? null,
    attemptCount: raw.attempt_count ?? 0,
    createdBy: raw.created_by ?? null,
    createdAt: raw.created_at ?? null,
    startedAt: raw.started_at ?? null,
    finishedAt: raw.finished_at ?? null,
  }
}

// ---- 技能 ----

export async function listSkills(
  status?: string,
): Promise<{ total: number; items: ChannelLSkill[] }> {
  const params: Record<string, string> = {}
  if (status) params.status = status
  const res = await client.get('/channel-l/skills', { params })
  const items = ((res.data?.items ?? []) as ChannelLSkillRaw[]).map(mapSkill)
  return { total: res.data?.total ?? items.length, items }
}

export async function listVersions(skillId: string): Promise<ChannelLSkillVersion[]> {
  const res = await client.get(`/channel-l/skills/${skillId}/versions`)
  return ((res.data ?? []) as ChannelLSkillVersionRaw[]).map(mapSkillVersion)
}

/** Markdown 导入：text 请求体（后端亦支持 multipart，这里只发文本）。 */
export async function importSkillMarkdown(markdown: string): Promise<ChannelLSkill> {
  const res = await client.post('/channel-l/skills/import', markdown, {
    headers: { 'Content-Type': 'text/markdown' },
  })
  return mapSkill(res.data as ChannelLSkillRaw)
}

/** 导出 Markdown 文本；versionId 缺省导出 published 版本。 */
export async function exportSkill(skillId: string, versionId?: string): Promise<string> {
  const params: Record<string, string> = {}
  if (versionId) params.version_id = versionId
  const res = await client.get(`/channel-l/skills/${skillId}/export`, {
    params,
    responseType: 'text',
  })
  return String(res.data)
}

// ---- 按需运行 ----

export async function listRuns(reportId?: string): Promise<ChannelLRun[]> {
  const params: Record<string, string> = {}
  if (reportId) params.report_id = reportId
  const res = await client.get('/channel-l/runs', { params })
  return ((res.data ?? []) as ChannelLRunRaw[]).map(mapRun)
}
