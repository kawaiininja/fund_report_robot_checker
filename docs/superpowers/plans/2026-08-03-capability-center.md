# 能力中心页面 Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 新增「能力中心」页面（`/capabilities`，仅 admin），将系统管理页的「审核通道」「审文技能」两模块完整迁入，导航插入「规则引擎」与「知识库管理」之间，系统管理页移除两模块入口。

**Architecture:** 纯前端搬迁（方案 A：整页搬迁）。新建 `CapabilityCenterView.vue` 承接 AdminView 的两个 tab（模板/脚本/样式原样搬入），AdminView 删除对应代码。后端接口与 RBAC 零改动，页面级权限复用现有 `meta.requiredRole` 路由守卫机制。

**Tech Stack:** Vue 3 `<script setup>` + TypeScript、Vue Router 4、Pinia、Vitest + @vue/test-utils（jsdom）。

**Spec:** `docs/superpowers/specs/2026-08-03-capability-center-design.md`

## Global Constraints

- 两模块功能与权限配置**完全不变**：所有业务逻辑代码逐字搬迁，不做"顺手优化"。
- 后端零改动（接口、RBAC、数据库均不动）。
- 新页面访问权限：`requiredRole: 'admin'`（与系统管理页一致）。
- 新页面 scoped 样式必须包含 4 个类：`.mono`、`.action-btns`、`.form-input`（含 `:focus`）、`.form-textarea`（含 `:focus`）。`.form-input`/`.form-textarea` 与全局 `styles/components.css:262-274` 同名，scoped 为覆盖关系，**省略会视觉回归**。
- 不加 tab 深链、不加 tab 切换重复加载守卫、不抽公共组件/util（YAGNI，保持现状行为）。
- 提交信息遵循仓库风格：中文 conventional commits（如 `feat(capability): …`），末尾加 `Co-Authored-By: Claude <noreply@anthropic.com>`。
- 测试命令：`cd frontend && npx vitest run [文件]`；构建验证：`cd frontend && npm run build`（含 `vue-tsc -b` 类型检查）。

---

### Task 1: 迁移测试先行 — capabilityCenter.spec.ts

**Files:**
- Rename: `frontend/src/views/__tests__/adminChannelL.spec.ts` → `frontend/src/views/__tests__/capabilityCenter.spec.ts`

**Interfaces:**
- Consumes: `@/api/admin` 的 `getSystemConfig` / `updateSystemConfig`；`@/api/channelL` 的 `listSkills/listVersions/importSkillMarkdown/exportSkill/listRuns`。
- Produces: `mountChannelsTab(configItems)` 测试辅助函数；三组既有用例（L fail-closed / U·B·C fail-open / L 按需子开关）+ 两个 tab 存在性断言。Task 2 的组件必须使其转绿。

- [ ] **Step 1: 重命名并改写测试文件**

```bash
cd frontend && git mv src/views/__tests__/adminChannelL.spec.ts src/views/__tests__/capabilityCenter.spec.ts
```

将文件内容整体替换为（与旧文件相比：挂载目标改为 `CapabilityCenterView`；删除 dictionary/scanner/pageConfig 冗余 mock；`@/api/admin` mock 收窄为两个函数；describe 更名；新增两个 tab 存在性用例）：

```ts
import { describe, it, expect, vi, beforeEach } from 'vitest'
import { mount, VueWrapper } from '@vue/test-utils'
import CapabilityCenterView from '../CapabilityCenterView.vue'
import { getSystemConfig, updateSystemConfig } from '@/api/admin'

vi.mock('@/api/admin', () => ({
  getSystemConfig: vi.fn().mockResolvedValue({ items: [] }),
  updateSystemConfig: vi.fn().mockResolvedValue({})
}))

vi.mock('@/api/channelL', () => ({
  listSkills: vi.fn().mockResolvedValue({ total: 0, items: [] }),
  listVersions: vi.fn().mockResolvedValue([]),
  importSkillMarkdown: vi.fn(),
  exportSkill: vi.fn(),
  listRuns: vi.fn().mockResolvedValue([])
}))

const mountChannelsTab = async (
  configItems: { key: string; value: string }[]
): Promise<VueWrapper> => {
  ;(getSystemConfig as ReturnType<typeof vi.fn>).mockResolvedValue({ items: configItems })
  const wrapper = mount(CapabilityCenterView, {
    global: {
      provide: { toast: { success: vi.fn(), error: vi.fn() } }
    }
  })

  const channelsTab = wrapper.findAll('.tab-item').find((t) => t.text().includes('审核通道'))
  expect(channelsTab).toBeDefined()
  await channelsTab!.trigger('click')
  await new Promise((resolve) => setTimeout(resolve, 10))
  return wrapper
}

const isChannelChecked = (wrapper: VueWrapper, labelText: string): boolean => {
  const label = wrapper.findAll('label').find((l) => l.text().includes(labelText))
  expect(label, `找不到包含「${labelText}」的 label`).toBeDefined()
  return (label!.find('input[type="checkbox"]').element as HTMLInputElement).checked
}

describe('能力中心：tab 结构', () => {
  it('包含「审核通道」与「审文技能」两个 tab', async () => {
    const wrapper = mount(CapabilityCenterView, {
      global: {
        provide: { toast: { success: vi.fn(), error: vi.fn() } }
      }
    })
    const tabTexts = wrapper.findAll('.tab-item').map((t) => t.text())
    expect(tabTexts.some((t) => t.includes('审核通道'))).toBe(true)
    expect(tabTexts.some((t) => t.includes('审文技能'))).toBe(true)
    expect(tabTexts).toHaveLength(2)
  })
})

describe('能力中心 审核通道：L fail-closed / U·B·C fail-open', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('key 缺失：L 未勾选，U/B/C 勾选', async () => {
    const wrapper = await mountChannelsTab([])
    expect(isChannelChecked(wrapper, '通道 L')).toBe(false)
    expect(isChannelChecked(wrapper, '通道 U')).toBe(true)
    expect(isChannelChecked(wrapper, '通道 B')).toBe(true)
    expect(isChannelChecked(wrapper, '通道 C')).toBe(true)
  })

  it('L 值为 "false"：未勾选', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_l_enabled', value: 'false' }
    ])
    expect(isChannelChecked(wrapper, '通道 L')).toBe(false)
  })

  it('L 值为垃圾值（"1"）：未勾选', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_l_enabled', value: '1' }
    ])
    expect(isChannelChecked(wrapper, '通道 L')).toBe(false)
  })

  it('L 值仅为 "true"：勾选', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_l_enabled', value: 'true' }
    ])
    expect(isChannelChecked(wrapper, '通道 L')).toBe(true)
  })

  it('L 值为 "  True  "（去空白 + 大小写不敏感）：勾选', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_l_enabled', value: '  True  ' }
    ])
    expect(isChannelChecked(wrapper, '通道 L')).toBe(true)
  })

  it('U/B/C 仅明确 "false" 时未勾选，其他值保持勾选', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_u_enabled', value: 'false' },
      { key: 'audit_channel_b_enabled', value: '0' },
      { key: 'audit_channel_c_enabled', value: 'garbage' }
    ])
    expect(isChannelChecked(wrapper, '通道 U')).toBe(false)
    expect(isChannelChecked(wrapper, '通道 B')).toBe(true)
    expect(isChannelChecked(wrapper, '通道 C')).toBe(true)
  })

  it('L 复选框文案标注默认关闭', async () => {
    const wrapper = await mountChannelsTab([])
    const label = wrapper.findAll('label').find((l) => l.text().includes('通道 L'))
    expect(label!.text()).toContain('默认关闭')
  })
})

describe('能力中心 审核通道：L 按需触发子开关（audit_channel_l_ondemand_enabled）', () => {
  beforeEach(() => {
    vi.clearAllMocks()
  })

  it('key 缺失：勾选（缺省开启）', async () => {
    const wrapper = await mountChannelsTab([])
    expect(isChannelChecked(wrapper, '允许审文机器人按需触发通道 L')).toBe(true)
  })

  it('值为 "false"：未勾选', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_l_ondemand_enabled', value: 'false' }
    ])
    expect(isChannelChecked(wrapper, '允许审文机器人按需触发通道 L')).toBe(false)
  })

  it('值为 "true"：勾选', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_l_ondemand_enabled', value: 'true' }
    ])
    expect(isChannelChecked(wrapper, '允许审文机器人按需触发通道 L')).toBe(true)
  })

  it('取消勾选并保存：经 system_config 写入 "false" 字符串', async () => {
    const wrapper = await mountChannelsTab([])
    const label = wrapper
      .findAll('label')
      .find((l) => l.text().includes('允许审文机器人按需触发通道 L'))
    await label!.find('input[type="checkbox"]').setValue(false)

    const saveBtn = wrapper.findAll('button').find((b) => b.text().includes('保存'))
    expect(saveBtn).toBeDefined()
    await saveBtn!.trigger('click')
    await new Promise((resolve) => setTimeout(resolve, 10))

    expect(updateSystemConfig).toHaveBeenCalledWith(
      expect.arrayContaining([
        expect.objectContaining({ key: 'audit_channel_l_ondemand_enabled', value: 'false' }),
      ]),
    )
  })

  it('勾选并保存：经 system_config 写入 "true" 字符串', async () => {
    const wrapper = await mountChannelsTab([
      { key: 'audit_channel_l_ondemand_enabled', value: 'false' }
    ])
    const label = wrapper
      .findAll('label')
      .find((l) => l.text().includes('允许审文机器人按需触发通道 L'))
    await label!.find('input[type="checkbox"]').setValue(true)

    const saveBtn = wrapper.findAll('button').find((b) => b.text().includes('保存'))
    await saveBtn!.trigger('click')
    await new Promise((resolve) => setTimeout(resolve, 10))

    expect(updateSystemConfig).toHaveBeenCalledWith(
      expect.arrayContaining([
        expect.objectContaining({ key: 'audit_channel_l_ondemand_enabled', value: 'true' }),
      ]),
    )
  })
})
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd frontend && npx vitest run src/views/__tests__/capabilityCenter.spec.ts`
Expected: FAIL — 报错 `Cannot find module '../CapabilityCenterView.vue'`（组件尚不存在）。

- [ ] **Step 3: Commit**

```bash
git add frontend/src/views/__tests__/capabilityCenter.spec.ts
git commit -m "test(capability): 审核通道用例迁移至能力中心 spec（挂载目标暂缺，红）"
```

---

### Task 2: 新建 CapabilityCenterView.vue

**Files:**
- Create: `frontend/src/views/CapabilityCenterView.vue`

**Interfaces:**
- Consumes: `@/api/admin` 的 `getSystemConfig` / `updateSystemConfig`；`@/api/channelL` 的 `listSkills/listVersions/importSkillMarkdown/exportSkill/listRuns` 及类型 `ChannelLSkill` / `ChannelLRun`；全局 `provide('toast')`。
- Produces: 默认导出的 Vue 组件（路由懒加载目标）。tab 栏两项：「🚦 审核通道」（默认激活）、「🤖 审文技能」。

- [ ] **Step 1: 创建组件文件**

以下内容为完整文件。业务逻辑逐字取自 AdminView.vue（仅删除与两模块无关代码），不要改写逻辑：

````vue
<script setup lang="ts">
/**
 * 能力中心
 * 承接自系统管理迁移的「审核通道」与「审文技能」两个模块，功能与权限配置不变。
 */
import { ref, onMounted, watch, inject } from 'vue'
import { getSystemConfig, updateSystemConfig } from '@/api/admin'
import {
  listSkills, listVersions, importSkillMarkdown, exportSkill, listRuns,
  type ChannelLSkill, type ChannelLRun,
} from '@/api/channelL'

const toast: any = inject('toast')
const activeTab = ref('channels')

// 审核通道开关
const channelU = ref(true)
const channelB = ref(true)
const channelC = ref(true)
const channelL = ref(false)
// 通道 L 按需触发子开关（独立于自动管线；缺省开启，仅显式 'false' 关闭）
const channelLOndemand = ref(true)
const channelLoading = ref(false)

// 审文技能（通道 L 技能治理，最小化 UI）
const skills = ref<ChannelLSkill[]>([])
const skillsLoading = ref(false)
const skillStatusFilter = ref('')
const skillVersionNumbers = ref<Record<string, number>>({})
const importMarkdown = ref('')
const importLoading = ref(false)
const runReportId = ref('')
const runs = ref<ChannelLRun[]>([])
const runsLoading = ref(false)

async function loadChannelConfig() {
  channelLoading.value = true
  try {
    const data = await getSystemConfig()
    const map = Object.fromEntries(
      ((data.items as { key: string; value: string }[]) || []).map((i) => [i.key, i.value]),
    )
    channelU.value = (map.audit_channel_u_enabled || '').trim().toLowerCase() !== 'false'
    channelB.value = (map.audit_channel_b_enabled || '').trim().toLowerCase() !== 'false'
    channelC.value = (map.audit_channel_c_enabled || '').trim().toLowerCase() !== 'false'
    channelL.value = (map.audit_channel_l_enabled || '').trim().toLowerCase() === 'true'
    channelLOndemand.value = (map.audit_channel_l_ondemand_enabled || '').trim().toLowerCase() !== 'false'
  } catch (e) {
    console.error('加载审核通道配置失败', e)
  } finally {
    channelLoading.value = false
  }
}

async function handleSaveChannels() {
  channelLoading.value = true
  try {
    await updateSystemConfig([
      { key: 'audit_channel_u_enabled', value: String(channelU.value), description: '审核通道U：UFA 底稿勾稽（仅 DOCX）' },
      { key: 'audit_channel_b_enabled', value: String(channelB.value), description: '审核通道B：DB 数值验证' },
      { key: 'audit_channel_c_enabled', value: String(channelC.value), description: '审核通道C：文字 AI 审核' },
      { key: 'audit_channel_l_enabled', value: String(channelL.value), description: '审核通道L：LLM 并发复核（全局总闸）' },
      { key: 'audit_channel_l_ondemand_enabled', value: String(channelLOndemand.value), description: '审核通道L：允许审文机器人按需触发（独立于自动管线开关）' },
    ])
    toast?.success?.('审核通道配置已保存，下次审核生效')
  } catch (e) {
    toast?.error?.('保存通道配置失败')
  } finally {
    channelLoading.value = false
  }
}

// ---- 审文技能（通道 L） ----

function extractErrorMessage(e: any, fallback: string): string {
  const detail = e?.response?.data?.detail
  return (detail && typeof detail === 'object' ? detail.message : detail) || fallback
}

async function loadChannelLSkills() {
  skillsLoading.value = true
  try {
    const res = await listSkills(skillStatusFilter.value || undefined)
    skills.value = res.items
    // 技能列表只带 published_version_id；按需查版本表解析版本号（管理页数据量小，可接受）
    skillVersionNumbers.value = {}
    await Promise.all(
      res.items
        .filter((s) => s.publishedVersionId)
        .map(async (s) => {
          try {
            const versions = await listVersions(s.skillId)
            const published = versions.find((v) => v.versionId === s.publishedVersionId)
            if (published) skillVersionNumbers.value[s.skillId] = published.version
          } catch {
            // 版本号解析失败时该列显示 —，不影响技能列表主流程
          }
        }),
    )
  } catch (e: any) {
    toast?.error?.(extractErrorMessage(e, '加载技能列表失败'))
  } finally {
    skillsLoading.value = false
  }
}

async function handleImportSkill() {
  if (!importMarkdown.value.trim()) {
    toast?.error?.('请粘贴技能 Markdown 内容')
    return
  }
  importLoading.value = true
  try {
    const skill = await importSkillMarkdown(importMarkdown.value)
    toast?.success?.(`技能「${skill.name}」导入成功`)
    importMarkdown.value = ''
    await loadChannelLSkills()
  } catch (e: any) {
    toast?.error?.(extractErrorMessage(e, '导入失败'))
  } finally {
    importLoading.value = false
  }
}

async function handleExportSkill(skill: ChannelLSkill) {
  try {
    const markdown = await exportSkill(skill.skillId)
    const blob = new Blob([markdown], { type: 'text/markdown;charset=utf-8' })
    const url = URL.createObjectURL(blob)
    const a = document.createElement('a')
    a.href = url
    a.download = `${skill.slug || skill.skillId}.md`
    a.click()
    // 延迟回收：同步 revoke 在旧版 Firefox 可能中断下载
    setTimeout(() => URL.revokeObjectURL(url), 0)
  } catch (e: any) {
    toast?.error?.(extractErrorMessage(e, '导出失败'))
  }
}

async function handleListRuns() {
  runsLoading.value = true
  try {
    runs.value = await listRuns(runReportId.value.trim() || undefined)
  } catch (e: any) {
    toast?.error?.(extractErrorMessage(e, '加载运行列表失败'))
  } finally {
    runsLoading.value = false
  }
}

function formatTime(iso: string | null): string {
  return iso ? new Date(iso).toLocaleString('zh-CN') : '—'
}

function skillStatusClass(status: string): string {
  if (status === 'published') return 'tag tag-success'
  if (status === 'archived') return 'tag tag-skip'
  return 'tag tag-info'
}

function runStatusClass(status: string): string {
  if (status === 'succeeded') return 'tag tag-success'
  if (status === 'failed' || status === 'cancelled') return 'tag tag-skip'
  return 'tag tag-info'
}

function formatProgress(progress: Record<string, unknown> | null): string {
  if (!progress) return '—'
  const { done, total } = progress
  if (typeof done === 'number' && typeof total === 'number') return `${done}/${total}`
  return '—'
}

onMounted(() => {
  loadChannelConfig()
})

watch(activeTab, (tab) => {
  if (tab === 'channels') loadChannelConfig()
  if (tab === 'skills') loadChannelLSkills()
})
</script>

<template>
  <div class="admin-page">
    <div class="tab-bar" style="margin-bottom: 20px;">
      <span class="tab-item" :class="{ active: activeTab === 'channels' }" @click="activeTab = 'channels'">🚦 审核通道</span>
      <span class="tab-item" :class="{ active: activeTab === 'skills' }" @click="activeTab = 'skills'">🤖 审文技能</span>
    </div>

    <!-- 审核通道 -->
    <div v-if="activeTab === 'channels'" class="card">
      <div class="card-header">
        <span class="card-title">审核通道</span>
      </div>
      <div class="form-container" style="padding: 20px;">
        <div class="form-group" style="max-width: 560px;">
          <label style="display: flex; align-items: center; gap: 8px;">
            <input type="checkbox" v-model="channelU"> 通道 U · UFA 底稿勾稽
          </label>
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px;">仅 DOCX；提取 UFA 底稿并做确定性数值勾稽，不依赖 LLM。</div>
        </div>
        <div class="form-group" style="max-width: 560px; margin-top: 16px;">
          <label style="display: flex; align-items: center; gap: 8px;">
            <input type="checkbox" v-model="channelB"> 通道 B · DB 数值验证
          </label>
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px;">提取数据与库内数据比对，不依赖 LLM。</div>
        </div>
        <div class="form-group" style="max-width: 560px; margin-top: 16px;">
          <label style="display: flex; align-items: center; gap: 8px;">
            <input type="checkbox" v-model="channelC"> 通道 C · 文字 AI 审核
          </label>
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px;">LLM 逐章节审查文字表述；未配置 LLM_API_KEY 时自动跳过。</div>
        </div>
        <div class="form-group" style="max-width: 560px; margin-top: 16px;">
          <label style="display: flex; align-items: center; gap: 8px;">
            <input type="checkbox" v-model="channelL"> 通道 L · LLM 并发复核（默认关闭；开启后仍需请求 llm_review=true）
          </label>
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 4px;">对已发现问题做 LLM 二次复核（并发 ≤5、超时 5 分钟）。全局总闸：关闭时任何审核都不做 LLM 复核。</div>
          <label style="display: flex; align-items: center; gap: 8px; margin-top: 8px; padding-left: 24px;">
            <input type="checkbox" v-model="channelLOndemand"> 允许审文机器人按需触发通道 L（独立于自动管线开关）
          </label>
        </div>
        <div style="margin-top: 16px;">
          <button class="btn btn-primary" :disabled="channelLoading" @click="handleSaveChannels">{{ channelLoading ? '保存中...' : '保存' }}</button>
        </div>
        <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">开关保存后对下一次审核生效（批量管线与手动触发均受控）；进行中的任务不受影响。</div>
      </div>
    </div>

    <!-- 审文技能（通道 L 技能治理） -->
    <div v-if="activeTab === 'skills'" class="card">
      <div class="card-header">
        <span class="card-title">审文技能（通道 L）</span>
        <div class="action-btns">
          <select v-model="skillStatusFilter" :disabled="skillsLoading" aria-label="技能状态筛选" @change="loadChannelLSkills" style="padding: 4px 8px; border: 1px solid var(--border); border-radius: 4px; font-size: 12px;">
            <option value="">全部状态</option>
            <option value="published">published</option>
            <option value="draft">draft</option>
            <option value="archived">archived</option>
          </select>
          <button class="btn btn-sm" :disabled="skillsLoading" @click="loadChannelLSkills">🔄 刷新</button>
        </div>
      </div>
      <div v-if="skillsLoading" style="text-align: center; padding: 40px; color: var(--text-sub);">加载中...</div>
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th>名称</th>
              <th>Slug</th>
              <th>模式</th>
              <th>状态</th>
              <th>已发布版本</th>
              <th>更新时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="skills.length === 0">
              <td colspan="7" style="text-align: center; color: var(--text-sub); padding: 40px;">暂无技能</td>
            </tr>
            <tr v-for="skill in skills" :key="skill.skillId">
              <td><strong>{{ skill.name }}</strong></td>
              <td><span class="mono">{{ skill.slug }}</span></td>
              <td><span class="tag tag-info">{{ skill.mode }}</span></td>
              <td><span :class="skillStatusClass(skill.status)">{{ skill.status }}</span></td>
              <td>
                <span v-if="skill.publishedVersionId && skillVersionNumbers[skill.skillId]">v{{ skillVersionNumbers[skill.skillId] }}</span>
                <span v-else style="color: var(--text-sub);">—</span>
              </td>
              <td><span class="mono">{{ formatTime(skill.updatedAt) }}</span></td>
              <td><button class="btn btn-sm" @click="handleExportSkill(skill)">导出 Markdown</button></td>
            </tr>
          </tbody>
        </table>
      </div>

      <!-- 导入技能 -->
      <div style="padding: 20px; border-top: 1px solid var(--border);">
        <div style="font-weight: 600; margin-bottom: 8px;">导入技能（Markdown）</div>
        <textarea
          v-model="importMarkdown"
          class="form-textarea"
          aria-label="技能 Markdown 内容"
          style="width: 100%; min-height: 120px; box-sizing: border-box;"
          placeholder="粘贴技能 Markdown 全文；校验失败整包拒绝，不产生部分写入"
        ></textarea>
        <div style="margin-top: 8px;">
          <button class="btn btn-primary" :disabled="importLoading" @click="handleImportSkill">{{ importLoading ? '导入中...' : '导入' }}</button>
        </div>
      </div>

      <!-- 按需运行台账 -->
      <div style="padding: 20px; border-top: 1px solid var(--border);">
        <div style="font-weight: 600; margin-bottom: 8px;">按需运行台账</div>
        <div style="display: flex; gap: 8px; margin-bottom: 12px;">
          <input v-model="runReportId" class="form-input" aria-label="运行台账报告 ID" style="max-width: 360px;" placeholder="报告 ID（留空查询全部可见运行）" />
          <button class="btn btn-sm" :disabled="runsLoading" @click="handleListRuns">{{ runsLoading ? '查询中...' : '查询' }}</button>
        </div>
        <div class="table-container">
          <table>
            <thead>
              <tr>
                <th>Run ID</th>
                <th>技能 ID</th>
                <th>状态</th>
                <th>进度</th>
                <th>触发方式</th>
                <th>创建时间</th>
              </tr>
            </thead>
            <tbody>
              <tr v-if="runs.length === 0">
                <td colspan="6" style="text-align: center; color: var(--text-sub); padding: 30px;">暂无运行记录</td>
              </tr>
              <tr v-for="run in runs" :key="run.runId">
                <td><span class="mono">{{ run.runId.substring(0, 8) }}</span></td>
                <td><span class="mono">{{ run.skillId.substring(0, 8) }}</span></td>
                <td><span :class="runStatusClass(run.status)">{{ run.status }}</span></td>
                <td>{{ formatProgress(run.progress) }}</td>
                <td>{{ run.trigger }}</td>
                <td><span class="mono">{{ formatTime(run.createdAt) }}</span></td>
              </tr>
            </tbody>
          </table>
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.mono {
  font-family: 'SF Mono', 'Menlo', monospace;
  font-size: 12px;
}

.action-btns {
  display: flex;
  gap: 6px;
}

.form-input,
.form-select {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  outline: none;
  font-family: inherit;
  background: white;
}

.form-input:focus,
.form-select:focus {
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.1);
}

.form-textarea {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  outline: none;
  font-family: inherit;
  resize: vertical;
  min-height: 60px;
}

.form-textarea:focus {
  border-color: var(--primary);
}
</style>
````

> 说明：`.form-input, .form-select` 合并规则照抄 AdminView（两 tab 未直接使用 `.form-select`，但同一条声明块原样复制可保证与迁移前渲染完全一致，无害）。`.form-row/.form-label` 等未使用的样式不复制。

- [ ] **Step 2: 运行测试确认转绿**

Run: `cd frontend && npx vitest run src/views/__tests__/capabilityCenter.spec.ts`
Expected: PASS（13 个用例全绿）。

- [ ] **Step 3: Commit**

```bash
git add frontend/src/views/CapabilityCenterView.vue
git commit -m "feat(capability): 新建能力中心页面，承接审核通道与审文技能模块"
```

---

### Task 3: 路由 + 导航接入

**Files:**
- Modify: `frontend/src/router/index.ts`（在 `/rules` 与 `/knowledge-base` 路由之间插入）
- Modify: `frontend/src/stores/app.ts:31-32`（navItems 在 Rules 与 KnowledgeBase 之间插入）
- Test: `frontend/src/views/__tests__/capabilityCenter.spec.ts`（追加 describe 块）

**Interfaces:**
- Consumes: Task 2 的 `CapabilityCenterView.vue` 默认导出。
- Produces: 路由记录 `{ path: '/capabilities', name: 'CapabilityCenter', meta: { title: '能力中心', icon: '🧩', requiredRole: 'admin' } }`；navItems 项 `{ name: 'CapabilityCenter', path: '/capabilities', title: '能力中心', icon: '🧩' }`。

- [ ] **Step 1: 写失败测试**

在 `capabilityCenter.spec.ts` 文件末尾追加：

```ts
describe('能力中心：导航与路由接入', () => {
  beforeEach(async () => {
    const { createPinia, setActivePinia } = await import('pinia')
    setActivePinia(createPinia())
  })

  it('navItems 中能力中心位于规则引擎与知识库管理之间', async () => {
    const { useAppStore } = await import('@/stores/app')
    const names = useAppStore().navItems.map((n) => n.name)
    const idxRules = names.indexOf('Rules')
    const idxCapability = names.indexOf('CapabilityCenter')
    const idxKb = names.indexOf('KnowledgeBase')
    expect(idxCapability).toBeGreaterThan(-1)
    expect(idxRules).toBeLessThan(idxCapability)
    expect(idxCapability).toBeLessThan(idxKb)
    const item = useAppStore().navItems[idxCapability]
    expect(item).toMatchObject({ path: '/capabilities', title: '能力中心', icon: '🧩' })
  })

  it('路由 /capabilities 存在且要求 admin 角色', async () => {
    const { default: router } = await import('@/router/index')
    const record = router.getRoutes().find((r) => r.name === 'CapabilityCenter')
    expect(record).toBeDefined()
    expect(record!.path).toBe('/capabilities')
    expect(record!.meta.requiredRole).toBe('admin')
    expect(record!.meta.title).toBe('能力中心')
  })
})
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd frontend && npx vitest run src/views/__tests__/capabilityCenter.spec.ts`
Expected: FAIL — `idxCapability` 为 -1；路由记录 undefined。

- [ ] **Step 3: 实现路由**

`frontend/src/router/index.ts`：在 `/rules` 路由块（含 `/formula-editor` redirect 块）之后、`/knowledge-base` 路由块之前插入：

```ts
    {
      path: '/capabilities',
      name: 'CapabilityCenter',
      component: () => import('@/views/CapabilityCenterView.vue'),
      meta: { title: '能力中心', icon: '🧩', requiredRole: 'admin' },
    },
```

- [ ] **Step 4: 实现导航**

`frontend/src/stores/app.ts` navItems 数组中，在 `{ name: 'Rules', ... }` 与 `{ name: 'KnowledgeBase', ... }` 之间插入：

```ts
    { name: 'CapabilityCenter', path: '/capabilities', title: '能力中心', icon: '🧩' },
```

- [ ] **Step 5: 运行测试确认转绿**

Run: `cd frontend && npx vitest run src/views/__tests__/capabilityCenter.spec.ts`
Expected: PASS（15 个用例全绿）。

- [ ] **Step 6: Commit**

```bash
git add frontend/src/router/index.ts frontend/src/stores/app.ts frontend/src/views/__tests__/capabilityCenter.spec.ts
git commit -m "feat(capability): 接入 /capabilities 路由（admin 守卫）与导航（规则引擎之后）"
```

---

### Task 4: AdminView 瘦身（移除两模块入口）

**Files:**
- Modify: `frontend/src/views/AdminView.vue`
- Test: `frontend/src/views/__tests__/AdminView.spec.ts`（追加负向断言用例）

**Interfaces:**
- Consumes: 无（纯删除）。
- Produces: AdminView 剩余 6 个 tab：users / datasource / logs / scanner / sysconfig / pageconfig。保留 `getSystemConfig`/`updateSystemConfig`（sysconfig tab 在用）、`inject('toast')`、`onMounted`、`watch` 等。

> 与 spec 的两处偏离（有意为之）：①「AdminView 无两模块入口」断言放在 `AdminView.spec.ts` 而非 spec 所述的 capabilityCenter.spec.ts——后者已按 spec 清理 dictionary/scanner/pageConfig mock，挂载 AdminView 需重新引入全部冗余 mock，自相矛盾；AdminView.spec.ts 既有 mock 齐全，是断言的天然位置。②spec 称「AdminView.spec.ts 不受影响」，本计划向其追加 1 个负向断言用例——这是移除入口的红-绿测试驱动所需，原有用例保持不动。

- [ ] **Step 1: 写失败测试**

在 `frontend/src/views/__tests__/AdminView.spec.ts` 的 `describe('AdminView.vue', ...)` 块内追加：

```ts
  it('tab 栏不再包含「审核通道」与「审文技能」入口', () => {
    const wrapper = mount(AdminView, {
      global: {
        provide: { toast: { success: vi.fn(), error: vi.fn() } }
      }
    })
    const tabTexts = wrapper.findAll('.tab-item').map((t) => t.text())
    expect(tabTexts.some((t) => t.includes('审核通道'))).toBe(false)
    expect(tabTexts.some((t) => t.includes('审文技能'))).toBe(false)
  })
```

- [ ] **Step 2: 运行测试确认失败**

Run: `cd frontend && npx vitest run src/views/__tests__/AdminView.spec.ts`
Expected: FAIL — 两个 `toBe(false)` 断言得到 true。

- [ ] **Step 3: 删除 AdminView 中的两模块代码**

按以下清单逐项删除（行号基于当前工作区版本，以内容锚点为准）：

1. **channelL API import**（第 16-19 行）：删除整个 `import { listSkills, ..., type ChannelLSkill, type ChannelLRun } from '@/api/channelL'` 块。
2. **审核通道开关 state**（第 80-87 行）：删除 `// 审核通道开关` 注释至 `const channelLoading = ref(false)`。
3. **审文技能 state**（第 89-98 行）：删除 `// 审文技能（通道 L 技能治理，最小化 UI）` 注释至 `const runsLoading = ref(false)`。
4. **通道配置函数**（第 216-253 行）：删除 `loadChannelConfig`、`handleSaveChannels` 两个函数及 `// ---- 审文技能（通道 L） ----` 注释行。
5. **技能相关函数**（第 255-353 行）：删除 `extractErrorMessage`、`loadChannelLSkills`、`handleImportSkill`、`handleExportSkill`、`handleListRuns`、`formatTime`、`skillStatusClass`、`runStatusClass`、`formatProgress`。
6. **watch 分支**（第 600-601 行）：删除 `if (tab === 'channels') loadChannelConfig()` 与 `if (tab === 'skills') loadChannelLSkills()` 两行。
7. **tab 栏两项**（第 834-835 行）：删除「🚦 审核通道」「🤖 审文技能」两个 `<span class="tab-item">`。
8. **审核通道模板区块**（第 1058-1096 行）：删除整个 `<div v-if="activeTab === 'channels'" class="card">…</div>`（含其前注释行 `<!-- 审核通道 -->`）。
9. **审文技能模板区块**（第 1098-1196 行）：删除整个 `<div v-if="activeTab === 'skills'" class="card">…</div>`（含其前注释行）。
10. **scoped 样式清理**：删除 `<style scoped>` 中 `.form-textarea {…}` 与 `.form-textarea:focus {…}` 两条规则（其唯一使用方是已删除的技能导入 textarea）。其余样式保留（`.form-input/.form-select/.mono/.action-btns/.form-row/.form-label` 等仍被其余 tab 与弹窗使用）。

> 注意保留：`getSystemConfig` / `updateSystemConfig` import（sysconfig tab 的 `loadSystemConfig`/`handleSaveConfig` 在用）；`inject`、`onMounted`、`watch` import。

- [ ] **Step 4: 运行测试确认转绿**

Run: `cd frontend && npx vitest run src/views/__tests__/AdminView.spec.ts src/views/__tests__/capabilityCenter.spec.ts`
Expected: PASS（AdminView 2 个用例 + capabilityCenter 15 个用例全绿）。

- [ ] **Step 5: Commit**

```bash
git add frontend/src/views/AdminView.vue frontend/src/views/__tests__/AdminView.spec.ts
git commit -m "refactor(admin): 系统管理移除审核通道与审文技能入口（已迁至能力中心）"
```

---

### Task 5: 全量验证

**Files:**
- 无新增改动（仅验证）。

- [ ] **Step 1: 全量测试**

Run: `cd frontend && npx vitest run`
Expected: 全部 spec 通过（含既有 AdminView/RulesView/formulaEditor/issuesViewTriage/reconGraph 用例）。

- [ ] **Step 2: 类型检查 + 构建**

Run: `cd frontend && npm run build`
Expected: `vue-tsc -b` 无类型错误（重点捕获：AdminView 删除后的残留引用、新组件 import 类型错误、未使用变量），`vite build` 成功。

- [ ] **Step 3: 手工核对清单**（开发服务器 `npm run dev` 下）

1. admin 登录：侧边栏「📐 规则引擎」与「🧠 知识库管理」之间出现「🧩 能力中心」。
2. 进入能力中心：默认展示审核通道 tab，5 个开关状态与迁移前一致；切换保存生效；审文技能 tab 列表/筛选/导入/导出/运行台账可用。
3. 系统管理页：tab 栏仅剩 6 项，无「审核通道」「审文技能」；其余 tab 功能正常（重点抽查全局配置保存，因共用 `getSystemConfig`）。
4. 非 admin 角色（如 auditor）直接访问 `/capabilities`：被路由守卫重定向到 `/dashboard`。

- [ ] **Step 4: 提交遗留改动（如有）**

若手工核对产生任何修正，单独提交；否则本任务无提交。
