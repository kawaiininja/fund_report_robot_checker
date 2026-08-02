import { describe, it, expect, vi, beforeEach } from 'vitest'
import {
  mapSkill,
  mapSkillVersion,
  mapRun,
  listSkills,
  listVersions,
  importSkillMarkdown,
  exportSkill,
  listRuns,
} from '../channelL'

vi.mock('../client', () => ({
  default: {
    get: vi.fn(),
    post: vi.fn(),
  },
  fetchWithAuth: vi.fn(),
}))

import client from '../client'

const mockedGet = vi.mocked(client.get)
const mockedPost = vi.mocked(client.post)

describe('mapSkill', () => {
  it('maps snake_case fields to camelCase (skill_id 来源)', () => {
    expect(mapSkill({ skill_id: 'x', mode: 'filter', status: 'published' }).skillId).toBe('x')
  })

  it('maps backend SkillOut shape (id 主键)', () => {
    const skill = mapSkill({
      id: 's1',
      slug: 'numeric-check',
      name: '数值复核',
      description: 'desc',
      mode: 'filter',
      status: 'published',
      published_version_id: 'v1',
      created_at: '2026-01-01T00:00:00',
      updated_at: '2026-01-02T00:00:00',
    })
    expect(skill).toEqual({
      skillId: 's1',
      slug: 'numeric-check',
      name: '数值复核',
      description: 'desc',
      mode: 'filter',
      status: 'published',
      publishedVersionId: 'v1',
      createdAt: '2026-01-01T00:00:00',
      updatedAt: '2026-01-02T00:00:00',
    })
  })

  it('handles null published_version_id', () => {
    expect(mapSkill({ id: 's1', published_version_id: null }).publishedVersionId).toBeNull()
  })

  it('defaults missing nullable fields to null', () => {
    const skill = mapSkill({ id: 's1' })
    expect(skill.createdAt).toBeNull()
    expect(skill.updatedAt).toBeNull()
    expect(skill.publishedVersionId).toBeNull()
  })
})

describe('mapSkillVersion', () => {
  it('maps snake_case fields to camelCase', () => {
    const version = mapSkillVersion({
      id: 'v1',
      skill_id: 's1',
      version: 3,
      state: 'published',
      title: 'v3',
      changelog: 'fix',
      published_at: '2026-01-03T00:00:00',
      created_at: '2026-01-01T00:00:00',
    })
    expect(version).toEqual({
      versionId: 'v1',
      skillId: 's1',
      version: 3,
      state: 'published',
      title: 'v3',
      changelog: 'fix',
      publishedAt: '2026-01-03T00:00:00',
      createdAt: '2026-01-01T00:00:00',
    })
  })

  it('handles null changelog / published_at', () => {
    const version = mapSkillVersion({ id: 'v1', changelog: null, published_at: null })
    expect(version.changelog).toBeNull()
    expect(version.publishedAt).toBeNull()
  })
})

describe('mapRun', () => {
  it('maps snake_case fields to camelCase', () => {
    const run = mapRun({
      run_id: 'r1',
      status: 'succeeded',
      skill_id: 's1',
      skill_version_id: 'v1',
      mode: 'filter',
      report_id: 'rep1',
      trigger: 'robot',
      progress: { done: 2, total: 3 },
      result_summary: { confirmed: 2 },
      error_message: null,
      attempt_count: 1,
      created_by: 'u1',
      created_at: '2026-01-01T00:00:00',
      started_at: '2026-01-01T00:00:01',
      finished_at: '2026-01-01T00:00:05',
    })
    expect(run.runId).toBe('r1')
    expect(run.skillVersionId).toBe('v1')
    expect(run.reportId).toBe('rep1')
    expect(run.progress).toEqual({ done: 2, total: 3 })
    expect(run.resultSummary).toEqual({ confirmed: 2 })
    expect(run.errorMessage).toBeNull()
    expect(run.attemptCount).toBe(1)
    expect(run.createdBy).toBe('u1')
    expect(run.createdAt).toBe('2026-01-01T00:00:00')
    expect(run.startedAt).toBe('2026-01-01T00:00:01')
    expect(run.finishedAt).toBe('2026-01-01T00:00:05')
  })

  it('handles null result_summary / progress', () => {
    const run = mapRun({ run_id: 'r1', result_summary: null, progress: null })
    expect(run.resultSummary).toBeNull()
    expect(run.progress).toBeNull()
  })

  it('defaults missing fields', () => {
    const run = mapRun({})
    expect(run.runId).toBe('')
    expect(run.attemptCount).toBe(0)
    expect(run.createdBy).toBeNull()
    expect(run.finishedAt).toBeNull()
  })
})

describe('channel-l api functions', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('listSkills passes status filter and maps items', async () => {
    mockedGet.mockResolvedValueOnce({
      data: {
        total: 1,
        items: [{ id: 's1', slug: 'x', name: 'X', mode: 'filter', status: 'published' }],
      },
    })
    const res = await listSkills('published')
    expect(mockedGet).toHaveBeenCalledWith('/channel-l/skills', {
      params: { status: 'published' },
    })
    expect(res.total).toBe(1)
    expect(res.items[0].skillId).toBe('s1')
  })

  it('listSkills without status sends no filter', async () => {
    mockedGet.mockResolvedValueOnce({ data: { total: 0, items: [] } })
    await listSkills()
    expect(mockedGet).toHaveBeenCalledWith('/channel-l/skills', { params: {} })
  })

  it('listVersions maps version list', async () => {
    mockedGet.mockResolvedValueOnce({
      data: [{ id: 'v1', skill_id: 's1', version: 2, state: 'draft' }],
    })
    const versions = await listVersions('s1')
    expect(mockedGet).toHaveBeenCalledWith('/channel-l/skills/s1/versions')
    expect(versions[0]).toMatchObject({ versionId: 'v1', skillId: 's1', version: 2 })
  })

  it('importSkillMarkdown posts raw markdown as text/markdown', async () => {
    mockedPost.mockResolvedValueOnce({
      data: { id: 's1', slug: 'x', name: 'X', mode: 'filter', status: 'draft' },
    })
    const skill = await importSkillMarkdown('# skill')
    expect(mockedPost).toHaveBeenCalledWith('/channel-l/skills/import', '# skill', {
      headers: { 'Content-Type': 'text/markdown' },
    })
    expect(skill.skillId).toBe('s1')
  })

  it('exportSkill requests text and passes version_id when given', async () => {
    mockedGet.mockResolvedValueOnce({ data: '# markdown' })
    const text = await exportSkill('s1', 'v1')
    expect(mockedGet).toHaveBeenCalledWith('/channel-l/skills/s1/export', {
      params: { version_id: 'v1' },
      responseType: 'text',
    })
    expect(text).toBe('# markdown')
  })

  it('exportSkill without versionId sends no version_id', async () => {
    mockedGet.mockResolvedValueOnce({ data: '# markdown' })
    await exportSkill('s1')
    expect(mockedGet).toHaveBeenCalledWith('/channel-l/skills/s1/export', {
      params: {},
      responseType: 'text',
    })
  })

  it('listRuns passes report_id and maps runs', async () => {
    mockedGet.mockResolvedValueOnce({
      data: [{ run_id: 'r1', status: 'queued', skill_id: 's1', skill_version_id: 'v1', report_id: 'rep1' }],
    })
    const runs = await listRuns('rep1')
    expect(mockedGet).toHaveBeenCalledWith('/channel-l/runs', {
      params: { report_id: 'rep1' },
    })
    expect(runs[0]).toMatchObject({ runId: 'r1', reportId: 'rep1', status: 'queued' })
  })

  it('listRuns without reportId sends no filter', async () => {
    mockedGet.mockResolvedValueOnce({ data: [] })
    await listRuns()
    expect(mockedGet).toHaveBeenCalledWith('/channel-l/runs', { params: {} })
  })
})
