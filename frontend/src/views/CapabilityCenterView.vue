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
