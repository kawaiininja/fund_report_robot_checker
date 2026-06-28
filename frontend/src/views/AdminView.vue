<script setup lang="ts">
/**
 * 系统管理
 * 增强版：4个Tab + 数据源配置 + 审计日志 + 模板管理 + 新增用户弹窗 + 数据源测试/配置弹窗
 * 已对接真实 API（用户列表 + 审计日志）
 */
import { ref, onMounted, watch } from 'vue'
import { listUsers, listAuditLogs, getSystemConfig, updateSystemConfig } from '@/api/admin'
import { getScannerStatus, configureScanner, startScanner, stopScanner, scanNow } from '@/api/scanner'
import type { ScannerStatus as ScannerStatusType } from '@/api/scanner'
import { inject } from 'vue'

const toast: any = inject('toast')
const activeTab = ref('users')

const users = ref<any[]>([])
const auditLogs = ref<any[]>([])
const loading = ref(false)

// 分页
const userPage = ref(1)
const logPage = ref(1)
const userTotal = ref(0)
const logTotal = ref(0)

// 审计日志筛选
const logFilter = ref({
  action: '',
  search: '',
})

// 新增用户弹窗
const showAddUserModal = ref(false)
const newUser = ref({ username: '', name: '', role: 'auditor', password: '' })
const addingUser = ref(false)

// 编辑用户弹窗
const showEditUserModal = ref(false)
const editingUser = ref<any>(null)

// 数据源配置弹窗
const showDsConfigModal = ref(false)
const editingDs = ref<any>(null)
const testingDs = ref(false)
const dsTestResult = ref('')

// 模板编辑弹窗
const showTemplateEditModal = ref(false)
const editingTemplate = ref<any>(null)

// 模板预览弹窗
const showTemplatePreviewModal = ref(false)
const previewingTemplate = ref<any>(null)

// 文件夹扫描
const scannerStatus = ref<ScannerStatusType>({ running: false, watchDir: null, processedCount: 0 })
const scannerConfig = ref({ watchDir: '', targetDir: '', intervalSeconds: 60 })
const scannerLoading = ref(false)
const scanNowResult = ref<any>(null)
const showScannerConfigModal = ref(false)

// 系统配置
const ufaTolerance = ref('0.01')
const configLoading = ref(false)

// 数据源配置
const dataSources = ref([
  { id: 'val', name: '估值系统', type: 'REST API', status: 'connected', lastSync: '—', endpoint: 'https://val.internal/api/v2', apiKey: '••••••••', syncInterval: '5min' },
  { id: 'ta', name: 'TA系统', type: 'REST API', status: 'connected', lastSync: '—', endpoint: 'https://ta.internal/api/v1', apiKey: '••••••••', syncInterval: '10min' },
  { id: 'idx', name: '指数行情系统', type: 'REST API', status: 'delayed', lastSync: '—', endpoint: 'https://idx.internal/api/v1', apiKey: '••••••••', syncInterval: '1min' },
  { id: 'doc', name: '文档存储', type: 'S3', status: 'connected', lastSync: '—', endpoint: 's3://audit-docs', apiKey: '••••••••', syncInterval: '实时' },
  { id: 'master', name: '产品主数据', type: 'REST API', status: 'connected', lastSync: '—', endpoint: 'https://master.internal/api/v1', apiKey: '••••••••', syncInterval: '30min' },
])

// 模板管理
const templates = ref([
  { id: 'T-001', name: '季报标准模板', type: '季报', version: 'v3.2', sections: 18, updatedAt: '2026-04-01', description: '适用于基金季度报告，包含18个标准章节和对应校验规则。', sectionList: ['重要提示', '基金产品概况', '主要财务指标', '净值表现', '利润分配', '投资组合报告', '前十名股票投资', '前十名债券投资', '投资组合附注', '开放式基金份额变动', '重大事件揭示', '备查文件目录'] },
  { id: 'T-002', name: '半年报标准模板', type: '半年报', version: 'v2.1', sections: 24, updatedAt: '2026-03-15', description: '适用于基金半年度报告，包含24个标准章节。', sectionList: ['重要提示', '基金简介', '主要财务指标', '基金净值表现', '管理人报告', '托管人报告', '信息披露', '投资组合报告', '前十名股票投资', '前十名债券投资', '投资组合附注', '开放式基金份额变动', '重大事件揭示', '备查文件目录'] },
  { id: 'T-003', name: '年报标准模板', type: '年报', version: 'v4.0', sections: 32, updatedAt: '2026-02-28', description: '适用于基金年度报告，包含32个标准章节和审计报告。', sectionList: ['重要提示', '基金简介', '主要财务指标', '基金净值表现', '管理人报告', '托管人报告', '信息披露', '审计报告', '资产负债表', '利润表', '所有者权益变动表', '投资组合报告', '前十名股票投资', '前十名债券投资', '投资组合附注', '开放式基金份额变动', '重大事件揭示', '备查文件目录'] },
])

async function loadUsers() {
  loading.value = true
  try {
    const data = await listUsers({ page: userPage.value, pageSize: 20 })
    users.value = (data.items || []).map((u: any) => ({
      id: u.id,
      username: u.username,
      name: u.display_name || u.username,
      role: u.role,
      status: u.is_active ? '活跃' : '未激活',
      lastLogin: u.last_login || '—',
      dataScope: '全部基金',
      selected: false,
    }))
    userTotal.value = data.total || 0
  } catch (e) {
    console.error('加载用户列表失败', e)
  } finally {
    loading.value = false
  }
}

async function loadAuditLogs() {
  loading.value = true
  try {
    const params: any = { page: logPage.value, pageSize: 20 }
    if (logFilter.value.action) params.action = logFilter.value.action
    const data = await listAuditLogs(params)
    auditLogs.value = (data.items || []).map((l: any) => ({
      id: l.id,
      time: l.created_at ? new Date(l.created_at).toLocaleString('zh-CN') : '—',
      user: l.user_id ? l.user_id.substring(0, 8) : '系统',
      action: l.action,
      target: l.target_type && l.target_id ? `${l.target_type}: ${l.target_id.substring(0, 8)}` : '—',
      detail: l.new_value ? JSON.stringify(l.new_value) : '',
    }))
    logTotal.value = data.total || 0
  } catch (e) {
    console.error('加载审计日志失败', e)
  } finally {
    loading.value = false
  }
}

async function loadSystemConfig() {
  configLoading.value = true
  try {
    const data = await getSystemConfig('ufa_reconciliation_tolerance')
    if (data.items && data.items.length > 0) {
      ufaTolerance.value = data.items[0].value
    }
  } catch (e) {
    console.error('加载系统配置失败', e)
  } finally {
    configLoading.value = false
  }
}

async function handleSaveConfig() {
  configLoading.value = true
  try {
    await updateSystemConfig([
      { key: 'ufa_reconciliation_tolerance', value: String(ufaTolerance.value), description: 'UFA 勾稽容差' }
    ])
    toast?.success?.('系统配置已保存')
  } catch (e) {
    toast?.error?.('保存配置失败')
  } finally {
    configLoading.value = false
  }
}

// 新增用户
async function handleAddUser() {
  if (!newUser.value.username || !newUser.value.name || !newUser.value.password) {
    toast?.error?.('请填写完整信息')
    return
  }
  addingUser.value = true
  try {
    // Mock: 直接添加到列表
    users.value.unshift({
      id: `u-${Date.now()}`,
      username: newUser.value.username,
      name: newUser.value.name,
      role: newUser.value.role,
      status: '活跃',
      lastLogin: '—',
      dataScope: '全部基金',
      selected: false,
    })
    userTotal.value++
    toast?.success?.('用户新增成功')
    showAddUserModal.value = false
    newUser.value = { username: '', name: '', role: 'auditor', password: '' }
  } catch (e) {
    toast?.error?.('新增用户失败')
  } finally {
    addingUser.value = false
  }
}

// 编辑用户
function openEditUser(user: any) {
  editingUser.value = { ...user }
  showEditUserModal.value = true
}

function handleEditUser() {
  if (!editingUser.value) return
  const idx = users.value.findIndex(u => u.id === editingUser.value.id)
  if (idx !== -1) {
    users.value[idx] = { ...editingUser.value }
    toast?.success?.('用户信息已更新')
  }
  showEditUserModal.value = false
}

// 数据源测试
async function testDatasource(_ds: any) {
  testingDs.value = true
  dsTestResult.value = ''
  try {
    await new Promise(r => setTimeout(r, 1500))
    const success = Math.random() > 0.2
    dsTestResult.value = success ? `✅ 连接成功，延迟 ${Math.floor(Math.random() * 50 + 10)}ms` : '❌ 连接失败，请检查配置'
  } finally {
    testingDs.value = false
  }
}

function handleTestDs(ds: any) {
  editingDs.value = { ...ds }
  dsTestResult.value = ''
  testDatasource(ds)
}

function openNewDsModal() {
  editingDs.value = { id: `new-${Date.now()}`, name: '', type: 'REST API', status: 'disconnected', lastSync: '—', endpoint: '', apiKey: '', syncInterval: '5min' }
  dsTestResult.value = ''
  showDsConfigModal.value = true
}

function openNewTemplateModal() {
  editingTemplate.value = { id: `T-${Date.now()}`, name: '', type: '季报', version: 'v1.0', sections: 0, updatedAt: new Date().toISOString().slice(0, 10), description: '', sectionList: [] }
  showTemplateEditModal.value = true
}

// 数据源配置
function openDsConfig(ds: any) {
  editingDs.value = { ...ds }
  dsTestResult.value = ''
  showDsConfigModal.value = true
}

function saveDsConfig() {
  if (!editingDs.value) return
  const idx = dataSources.value.findIndex(d => d.id === editingDs.value.id)
  if (idx !== -1) {
    dataSources.value[idx] = { ...editingDs.value }
    toast?.success?.('数据源配置已保存')
  }
  showDsConfigModal.value = false
}

// 模板编辑
function openTemplateEdit(tpl: any) {
  editingTemplate.value = { ...tpl }
  showTemplateEditModal.value = true
}

function saveTemplateEdit() {
  if (!editingTemplate.value) return
  const idx = templates.value.findIndex(t => t.id === editingTemplate.value.id)
  if (idx !== -1) {
    templates.value[idx] = { ...editingTemplate.value }
    toast?.success?.('模板已更新')
  }
  showTemplateEditModal.value = false
}

// 模板预览
function openTemplatePreview(tpl: any) {
  previewingTemplate.value = tpl
  showTemplatePreviewModal.value = true
}

onMounted(() => {
  loadUsers()
})

watch(activeTab, (tab) => {
  if (tab === 'users' && users.value.length === 0) loadUsers()
  if (tab === 'logs' && auditLogs.value.length === 0) loadAuditLogs()
  if (tab === 'scanner') loadScannerStatus()
  if (tab === 'sysconfig') loadSystemConfig()
})

// ---- 文件夹扫描 ----

async function loadScannerStatus() {
  try {
    scannerStatus.value = await getScannerStatus()
    if (scannerStatus.value.watchDir && !scannerConfig.value.watchDir) {
      scannerConfig.value.watchDir = scannerStatus.value.watchDir
    }
  } catch {
    scannerStatus.value = { running: false, watchDir: null, processedCount: 0 }
  }
}

async function handleConfigureScanner() {
  if (!scannerConfig.value.watchDir) {
    toast?.error?.('请填写监控目录路径')
    return
  }
  if (!scannerConfig.value.targetDir) {
    toast?.error?.('请填写目标目录路径')
    return
  }
  scannerLoading.value = true
  try {
    await configureScanner({
      watchDir: scannerConfig.value.watchDir,
      targetDir: scannerConfig.value.targetDir,
      intervalSeconds: scannerConfig.value.intervalSeconds,
    })
    toast?.success?.('扫描器配置已保存')
    showScannerConfigModal.value = false
    await loadScannerStatus()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail?.message || '配置失败')
  } finally {
    scannerLoading.value = false
  }
}

async function handleStartScanner() {
  scannerLoading.value = true
  try {
    await startScanner()
    toast?.success?.('扫描器已启动')
    await loadScannerStatus()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail?.message || '启动失败')
  } finally {
    scannerLoading.value = false
  }
}

async function handleStopScanner() {
  scannerLoading.value = true
  try {
    await stopScanner()
    toast?.success?.('扫描器已停止')
    await loadScannerStatus()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail?.message || '停止失败')
  } finally {
    scannerLoading.value = false
  }
}

async function handleScanNow() {
  scannerLoading.value = true
  scanNowResult.value = null
  try {
    scanNowResult.value = await scanNow()
    toast?.success?.(`发现 ${scanNowResult.value.discovered_files} 个新文件`)
    await loadScannerStatus()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail?.message || '扫描失败')
  } finally {
    scannerLoading.value = false
  }
}
</script>

<template>
  <div class="admin-page">
    <div class="tab-bar" style="margin-bottom: 20px;">
      <span class="tab-item" :class="{ active: activeTab === 'users' }" @click="activeTab = 'users'">👥 用户管理</span>
      <span class="tab-item" :class="{ active: activeTab === 'datasource' }" @click="activeTab = 'datasource'">🔌 数据源配置</span>
      <span class="tab-item" :class="{ active: activeTab === 'logs' }" @click="activeTab = 'logs'">📜 审计日志</span>
      <span class="tab-item" :class="{ active: activeTab === 'templates' }" @click="activeTab = 'templates'">📐 模板管理</span>
      <span class="tab-item" :class="{ active: activeTab === 'scanner' }" @click="activeTab = 'scanner'">📂 文件夹扫描</span>
      <span class="tab-item" :class="{ active: activeTab === 'sysconfig' }" @click="activeTab = 'sysconfig'">⚙️ 全局配置</span>
    </div>

    <!-- 用户管理 -->
    <div v-if="activeTab === 'users'" class="card">
      <div class="card-header">
        <span class="card-title">用户列表 ({{ userTotal }})</span>
        <button class="btn btn-primary" @click="showAddUserModal = true">+ 新增用户</button>
      </div>
      <div v-if="loading" style="text-align: center; padding: 40px; color: var(--text-sub);">加载中...</div>
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th>用户名</th>
              <th>姓名</th>
              <th>角色</th>
              <th>数据权限范围</th>
              <th>状态</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="users.length === 0">
              <td colspan="6" style="text-align: center; color: var(--text-sub); padding: 40px;">暂无用户数据</td>
            </tr>
            <tr v-for="user in users" :key="user.id">
              <td><span class="mono">{{ user.username }}</span></td>
              <td>{{ user.name }}</td>
              <td><span class="tag tag-primary">{{ user.role }}</span></td>
              <td>{{ user.dataScope }}</td>
              <td><span :class="user.status === '活跃' ? 'tag tag-success' : 'tag tag-skip'">{{ user.status }}</span></td>
              <td><button class="btn btn-sm" @click="openEditUser(user)">编辑</button></td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 数据源配置 -->
    <div v-if="activeTab === 'datasource'" class="card">
      <div class="card-header">
        <span class="card-title">数据源配置</span>
        <button class="btn btn-primary" @click="openNewDsModal">+ 新增数据源</button>
      </div>
      <div class="table-container">
        <table>
          <thead>
            <tr>
              <th>名称</th>
              <th>类型</th>
              <th>接入地址</th>
              <th>状态</th>
              <th>同步频率</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="ds in dataSources" :key="ds.id">
              <td><strong>{{ ds.name }}</strong></td>
              <td><span class="tag tag-info">{{ ds.type }}</span></td>
              <td><span class="mono" style="font-size: 11px;">{{ ds.endpoint }}</span></td>
              <td>
                <span class="ds-status" :class="ds.status">
                  <span class="status-dot" :class="ds.status === 'connected' ? 'success' : 'warning'"></span>
                  {{ ds.status === 'connected' ? '已连接' : ds.status === 'delayed' ? '延迟' : '未连接' }}
                </span>
              </td>
              <td>{{ ds.syncInterval }}</td>
              <td>
                <div class="action-btns">
                  <button class="btn btn-sm" @click="handleTestDs(ds)">测试</button>
                  <button class="btn btn-sm" @click="openDsConfig(ds)">配置</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 审计日志 -->
    <div v-if="activeTab === 'logs'" class="card">
      <div class="card-header">
        <span class="card-title">审计日志 ({{ logTotal }})</span>
        <div class="action-btns">
          <select v-model="logFilter.action" @change="loadAuditLogs" style="padding: 4px 8px; border: 1px solid var(--border); border-radius: 4px; font-size: 12px;">
            <option value="">全部操作</option><option>trigger_audit</option><option>upload_report</option><option>update_issue_status</option><option>create_rule</option><option>toggle_rule</option>
          </select>
          <button class="btn btn-sm" @click="loadAuditLogs">🔄 刷新</button>
        </div>
      </div>
      <div v-if="loading" style="text-align: center; padding: 40px; color: var(--text-sub);">加载中...</div>
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th>时间</th>
              <th>操作人</th>
              <th>操作类型</th>
              <th>操作对象</th>
              <th>详情</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="auditLogs.length === 0">
              <td colspan="5" style="text-align: center; color: var(--text-sub); padding: 40px;">暂无审计日志</td>
            </tr>
            <tr v-for="log in auditLogs" :key="log.id">
              <td><span class="mono">{{ log.time }}</span></td>
              <td>{{ log.user }}</td>
              <td><span class="tag tag-primary">{{ log.action }}</span></td>
              <td>{{ log.target }}</td>
              <td>{{ log.detail }}</td>
            </tr>
          </tbody>
        </table>
      </div>
      <div class="pagination" style="display: flex; justify-content: space-between; padding-top: 12px; border-top: 1px solid var(--border); margin-top: 8px;">
        <div style="font-size: 12px; color: var(--text-sub);">共 {{ logTotal }} 条</div>
        <div style="display: flex; gap: 4px;">
          <button class="btn btn-sm" :disabled="logPage <= 1" @click="logPage--; loadAuditLogs()">上一页</button>
          <button class="btn btn-sm active" style="background: var(--primary); color: white; border-color: var(--primary);">{{ logPage }}</button>
          <button class="btn btn-sm" @click="logPage++; loadAuditLogs()">下一页</button>
        </div>
      </div>
    </div>

    <!-- 模板管理 -->
    <div v-if="activeTab === 'templates'" class="card">
      <div class="card-header">
        <span class="card-title">标准模板</span>
        <button class="btn btn-primary" @click="openNewTemplateModal">+ 新增模板</button>
      </div>
      <div class="table-container">
        <table>
          <thead>
            <tr>
              <th>模板编号</th>
              <th>模板名称</th>
              <th>适用报告类型</th>
              <th>版本</th>
              <th>章节数</th>
              <th>更新时间</th>
              <th>操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="tpl in templates" :key="tpl.id">
              <td><span class="tag tag-primary">{{ tpl.id }}</span></td>
              <td>{{ tpl.name }}</td>
              <td>{{ tpl.type }}</td>
              <td><span class="mono">{{ tpl.version }}</span></td>
              <td>{{ tpl.sections }}</td>
              <td>{{ tpl.updatedAt }}</td>
              <td>
                <div class="action-btns">
                  <button class="btn btn-sm" @click="openTemplateEdit(tpl)">编辑</button>
                  <button class="btn btn-sm" @click="openTemplatePreview(tpl)">预览</button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>

    <!-- 文件夹扫描 -->
    <div v-if="activeTab === 'scanner'" class="card">
      <div class="card-header">
        <span class="card-title">文件夹扫描</span>
        <button class="btn btn-sm" @click="loadScannerStatus">🔄 刷新状态</button>
      </div>
      <!-- 状态概览 -->
      <div class="scanner-status-bar">
        <div class="scanner-stat">
          <span class="scanner-stat-label">运行状态</span>
          <span class="scanner-stat-value">
            <span class="status-dot" :class="scannerStatus.running ? 'success' : 'idle'"></span>
            {{ scannerStatus.running ? '运行中' : '未启动' }}
          </span>
        </div>
        <div class="scanner-stat">
          <span class="scanner-stat-label">监控目录</span>
          <span class="scanner-stat-value mono">{{ scannerStatus.watchDir || '—' }}</span>
        </div>
        <div class="scanner-stat">
          <span class="scanner-stat-label">已处理文件</span>
          <span class="scanner-stat-value">{{ scannerStatus.processedCount }}</span>
        </div>
      </div>
      <!-- 操作按钮 -->
      <div class="scanner-actions">
        <button class="btn btn-primary" @click="showScannerConfigModal = true">⚙️ 配置扫描器</button>
        <button v-if="!scannerStatus.running" class="btn btn-success" :disabled="!scannerStatus.watchDir || scannerLoading" @click="handleStartScanner">▶ 启动扫描</button>
        <button v-else class="btn btn-danger" :disabled="scannerLoading" @click="handleStopScanner">⏹ 停止扫描</button>
        <button class="btn" :disabled="!scannerStatus.watchDir || scannerLoading" @click="handleScanNow">🔍 立即扫描一次</button>
      </div>
      <!-- 扫描结果 -->
      <div v-if="scanNowResult" class="scanner-result">
        <div style="font-weight: 600; margin-bottom: 8px;">扫描结果：发现 {{ scanNowResult.discovered_files }} 个新文件</div>
        <div v-if="scanNowResult.files && scanNowResult.files.length > 0" class="table-container">
          <table>
            <thead>
              <tr><th>文件名</th><th>类型</th><th>分类</th></tr>
            </thead>
            <tbody>
              <tr v-for="(f, i) in scanNowResult.files" :key="i">
                <td><span class="mono">{{ f.filename }}</span></td>
                <td><span class="tag tag-info">{{ f.file_type }}</span></td>
                <td>{{ f.classification?.report_type_label || '未识别' }}</td>
              </tr>
            </tbody>
          </table>
        </div>
        <div v-else style="color: var(--text-sub); font-size: 13px;">未发现符合条件的新文件（文件名需包含“年度报告”“中期报告”或“季度报告”任一关键词）</div>
      </div>
      <!-- 使用说明 -->
      <div class="scanner-help">
        <div style="font-weight: 600; margin-bottom: 6px;">使用说明</div>
        <ul>
          <li>文件名只需包含 <code>年度报告</code>、<code>中期报告</code> 或 <code>季度报告</code> 任一关键词即可被识别，例如 <code class="mono">华夏成长000001_2025年年度报告.docx</code>、<code class="mono">2026年中期报告_040008.pdf</code></li>
          <li>系统会自动提取文件名中的基金代码（4-8位数字）与年份（20XX）；季度报告未标明具体季度时默认按一季度处理</li>
          <li>基金代码需在系统中已登记，否则文件会被跳过</li>
          <li>已处理文件不会重复触发审核</li>
        </ul>
      </div>
    </div>

    <!-- 全局配置 -->
    <div v-if="activeTab === 'sysconfig'" class="card">
      <div class="card-header">
        <span class="card-title">全局配置</span>
      </div>
      <div class="form-container" style="padding: 20px;">
        <div class="form-group" style="max-width: 400px;">
          <label>UFA 勾稽容差</label>
          <div style="display: flex; gap: 10px;">
            <input type="number" step="0.01" class="form-control" v-model="ufaTolerance" placeholder="默认 0.01">
            <button class="btn btn-primary" :disabled="configLoading" @click="handleSaveConfig">{{ configLoading ? '保存中...' : '保存' }}</button>
          </div>
          <div style="font-size: 12px; color: var(--text-sub); margin-top: 8px;">控制数值稽核比对时的最大允许误差范围。</div>
        </div>
      </div>
    </div>

    <!-- 新增用户弹窗 -->
    <div v-if="showAddUserModal" class="modal-overlay active" @click.self="showAddUserModal = false">
      <div class="modal" style="width: 480px;">
        <div class="modal-header">👤 新增用户</div>
        <div class="modal-body">
          <div class="form-row">
            <label class="form-label">用户名</label>
            <input v-model="newUser.username" class="form-input" placeholder="登录用户名" />
          </div>
          <div class="form-row">
            <label class="form-label">姓名</label>
            <input v-model="newUser.name" class="form-input" placeholder="真实姓名" />
          </div>
          <div class="form-row">
            <label class="form-label">角色</label>
            <select v-model="newUser.role" class="form-select">
              <option value="admin">管理员</option>
              <option value="reviewer">复核人</option>
              <option value="submitter">提交人</option>
              <option value="auditor">审核人</option>
              <option value="observer">观察者</option>
            </select>
          </div>
          <div class="form-row">
            <label class="form-label">初始密码</label>
            <input v-model="newUser.password" type="password" class="form-input" placeholder="至少6位" />
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showAddUserModal = false">取消</button>
          <button class="btn btn-primary" :disabled="addingUser" @click="handleAddUser">{{ addingUser ? '创建中...' : '确认创建' }}</button>
        </div>
      </div>
    </div>

    <!-- 编辑用户弹窗 -->
    <div v-if="showEditUserModal" class="modal-overlay active" @click.self="showEditUserModal = false">
      <div class="modal" style="width: 480px;">
        <div class="modal-header">✏️ 编辑用户</div>
        <div class="modal-body" v-if="editingUser">
          <div class="form-row">
            <label class="form-label">用户名</label>
            <input :value="editingUser.username" class="form-input" disabled />
          </div>
          <div class="form-row">
            <label class="form-label">姓名</label>
            <input v-model="editingUser.name" class="form-input" />
          </div>
          <div class="form-row">
            <label class="form-label">角色</label>
            <select v-model="editingUser.role" class="form-select">
              <option value="admin">管理员</option>
              <option value="reviewer">复核人</option>
              <option value="submitter">提交人</option>
              <option value="auditor">审核人</option>
              <option value="observer">观察者</option>
            </select>
          </div>
          <div class="form-row">
            <label class="form-label">状态</label>
            <select v-model="editingUser.status" class="form-select">
              <option>活跃</option>
              <option>未激活</option>
            </select>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showEditUserModal = false">取消</button>
          <button class="btn btn-primary" @click="handleEditUser">保存</button>
        </div>
      </div>
    </div>

    <!-- 数据源配置弹窗 -->
    <div v-if="showDsConfigModal" class="modal-overlay active" @click.self="showDsConfigModal = false">
      <div class="modal" style="width: 560px;">
        <div class="modal-header">🔌 数据源配置</div>
        <div class="modal-body" v-if="editingDs">
          <div class="form-row">
            <label class="form-label">名称</label>
            <input v-model="editingDs.name" class="form-input" placeholder="数据源名称" />
          </div>
          <div class="form-row">
            <label class="form-label">类型</label>
            <select v-model="editingDs.type" class="form-select">
              <option>REST API</option>
              <option>S3</option>
              <option>数据库</option>
              <option>消息队列</option>
            </select>
          </div>
          <div class="form-row">
            <label class="form-label">接入地址</label>
            <input v-model="editingDs.endpoint" class="form-input" placeholder="https://..." />
          </div>
          <div class="form-row">
            <label class="form-label">API Key</label>
            <input v-model="editingDs.apiKey" type="password" class="form-input" placeholder="sk-..." />
          </div>
          <div class="form-row">
            <label class="form-label">同步频率</label>
            <select v-model="editingDs.syncInterval" class="form-select">
              <option>实时</option>
              <option>1min</option>
              <option>5min</option>
              <option>10min</option>
              <option>30min</option>
              <option>1h</option>
            </select>
          </div>
          <div v-if="dsTestResult" class="ds-test-result" :class="dsTestResult.startsWith('✅') ? 'test-success' : 'test-fail'">
            {{ dsTestResult }}
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="testDatasource(editingDs)" :disabled="testingDs">{{ testingDs ? '测试中...' : '🔍 测试连接' }}</button>
          <div style="flex:1"></div>
          <button class="btn" @click="showDsConfigModal = false">取消</button>
          <button class="btn btn-primary" @click="saveDsConfig">保存配置</button>
        </div>
      </div>
    </div>

    <!-- 模板编辑弹窗 -->
    <div v-if="showTemplateEditModal" class="modal-overlay active" @click.self="showTemplateEditModal = false">
      <div class="modal" style="width: 560px;">
        <div class="modal-header">📐 编辑模板</div>
        <div class="modal-body" v-if="editingTemplate">
          <div class="form-row">
            <label class="form-label">模板名称</label>
            <input v-model="editingTemplate.name" class="form-input" />
          </div>
          <div class="form-row">
            <label class="form-label">适用报告类型</label>
            <select v-model="editingTemplate.type" class="form-select">
              <option>季报</option>
              <option>半年报</option>
              <option>年报</option>
            </select>
          </div>
          <div class="form-row">
            <label class="form-label">版本</label>
            <input v-model="editingTemplate.version" class="form-input" />
          </div>
          <div class="form-row">
            <label class="form-label">描述</label>
            <textarea v-model="editingTemplate.description" class="form-textarea" rows="3"></textarea>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showTemplateEditModal = false">取消</button>
          <button class="btn btn-primary" @click="saveTemplateEdit">保存</button>
        </div>
      </div>
    </div>

    <!-- 模板预览弹窗 -->
    <div v-if="showTemplatePreviewModal" class="modal-overlay active" @click.self="showTemplatePreviewModal = false">
      <div class="modal" style="width: 560px;">
        <div class="modal-header">👁️ 模板预览 — {{ previewingTemplate?.name }}</div>
        <div class="modal-body" v-if="previewingTemplate">
          <div style="margin-bottom: 12px;">
            <span class="tag tag-primary">{{ previewingTemplate.type }}</span>
            <span class="tag tag-info" style="margin-left: 6px;">{{ previewingTemplate.version }}</span>
            <span class="tag" style="margin-left: 6px; background: #F3F4F6;">{{ previewingTemplate.sections }} 章节</span>
          </div>
          <div style="font-size: 13px; color: var(--text-sub); margin-bottom: 12px;">{{ previewingTemplate.description }}</div>
          <div style="font-size: 12px; font-weight: 600; margin-bottom: 8px;">章节列表</div>
          <div class="template-sections">
            <div v-for="(section, i) in previewingTemplate.sectionList" :key="i" class="tpl-section-item">
              <span class="tpl-section-num">{{ Number(i) + 1 }}</span>
              <span>{{ section }}</span>
            </div>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showTemplatePreviewModal = false">关闭</button>
        </div>
      </div>
    </div>

    <!-- 文件夹扫描配置弹窗 -->
    <div v-if="showScannerConfigModal" class="modal-overlay active" @click.self="showScannerConfigModal = false">
      <div class="modal" style="width: 560px;">
        <div class="modal-header">⚙️ 配置扫描器</div>
        <div class="modal-body">
          <div class="form-row">
            <label class="form-label">监控目录 <span style="color: #EF4444;">*</span></label>
            <input v-model="scannerConfig.watchDir" class="form-input" placeholder="/path/to/watch" />
            <span style="font-size: 11px; color: var(--text-sub);">扫描器将监控此目录下的 Word/PDF 文件</span>
          </div>
          <div class="form-row">
            <label class="form-label">目标目录 <span style="color: #EF4444;">*</span></label>
            <input v-model="scannerConfig.targetDir" class="form-input" placeholder="/path/to/target" />
            <span style="font-size: 11px; color: var(--text-sub);">扫描到的文件将搬运至此目录，搬运成功后自动删除监控目录中的源文件</span>
          </div>
          <div class="form-row">
            <label class="form-label">扫描间隔（秒）</label>
            <select v-model.number="scannerConfig.intervalSeconds" class="form-select">
              <option :value="30">30秒</option>
              <option :value="60">60秒</option>
              <option :value="120">2分钟</option>
              <option :value="300">5分钟</option>
              <option :value="600">10分钟</option>
            </select>
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showScannerConfigModal = false">取消</button>
          <button class="btn btn-primary" :disabled="scannerLoading" @click="handleConfigureScanner">{{ scannerLoading ? '保存中...' : '保存配置' }}</button>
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

.ds-status {
  display: flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
}

.form-row {
  display: flex;
  flex-direction: column;
  gap: 4px;
  margin-bottom: 12px;
}

.form-label {
  font-size: 12px;
  font-weight: 500;
  color: var(--text-sub);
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

.ds-test-result {
  padding: 8px 12px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 500;
  margin-top: 4px;
}

.test-success {
  background: #F0FDF4;
  color: #15803D;
}

.test-fail {
  background: #FEF2F2;
  color: #B91C1C;
}

.template-sections {
  display: flex;
  flex-direction: column;
  gap: 4px;
  max-height: 240px;
  overflow-y: auto;
  border: 1px solid var(--border);
  border-radius: 6px;
  padding: 6px;
}

.tpl-section-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 8px;
  font-size: 12px;
  border-radius: 4px;
}

.tpl-section-item:hover {
  background: #F8FAFC;
}

.tpl-section-num {
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #EEF2FF;
  color: var(--primary);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 10px;
  font-weight: 600;
  flex-shrink: 0;
}

.scanner-status-bar {
  display: flex;
  gap: 24px;
  padding: 16px;
  background: #F8FAFC;
  border-radius: 8px;
  margin-bottom: 16px;
}

.scanner-stat {
  display: flex;
  flex-direction: column;
  gap: 4px;
}

.scanner-stat-label {
  font-size: 11px;
  color: var(--text-sub);
  font-weight: 500;
}

.scanner-stat-value {
  font-size: 14px;
  font-weight: 600;
  display: flex;
  align-items: center;
  gap: 6px;
}

.status-dot.idle {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  background: #D1D5DB;
  display: inline-block;
}

.scanner-actions {
  display: flex;
  gap: 8px;
  margin-bottom: 16px;
}

.btn-success {
  background: #10B981;
  color: white;
  border-color: #10B981;
}

.btn-success:hover:not(:disabled) {
  background: #059669;
  border-color: #059669;
}

.btn-danger {
  background: #EF4444;
  color: white;
  border-color: #EF4444;
}

.btn-danger:hover:not(:disabled) {
  background: #DC2626;
  border-color: #DC2626;
}

.btn-danger-text {
  color: #EF4444;
}

.btn-danger-text:hover:not(:disabled) {
  color: #DC2626;
  background: #FEF2F2;
}

.scanner-result {
  padding: 12px 16px;
  background: #F0FDF4;
  border: 1px solid #BBF7D0;
  border-radius: 8px;
  margin-bottom: 16px;
}

.scanner-help {
  padding: 12px 16px;
  background: #FFFBEB;
  border: 1px solid #FDE68A;
  border-radius: 8px;
  font-size: 13px;
  color: #92400E;
}

.scanner-help ul {
  margin: 4px 0 0 0;
  padding-left: 20px;
}

.scanner-help li {
  margin-bottom: 4px;
}

.scanner-help code {
  background: #FEF3C7;
  padding: 1px 4px;
  border-radius: 3px;
  font-size: 12px;
}

</style>
