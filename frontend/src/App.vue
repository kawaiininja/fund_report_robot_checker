<script setup lang="ts">
import { ref, watch, computed, inject, onMounted, onUnmounted } from 'vue'
import { storeToRefs } from 'pinia'
import { useRoute, useRouter } from 'vue-router'
import { useAppStore } from '@/stores/app'
import { globalSearch as apiGlobalSearch } from '@/api/search'
import { listReports } from '@/api/report'
import { changePassword } from '@/api/auth'
import RobotFab from '@/components/RobotFab.vue'
import RobotChatPanel from '@/components/RobotChatPanel.vue'
import ToastNotify from '@/components/ToastNotify.vue'

const route = useRoute()
const router = useRouter()
const appStore = useAppStore()

// 批量处理流程监控任务运行状态（驱动品牌区在线/离线指示灯）
// 顶部 pill：处理中报告数量（待提取 + 待审核 + 审核中）
const { batchRunning, auditingCount, isLoggedIn } = storeToRefs(appStore)

let batchStatusTimer: ReturnType<typeof setInterval> | null = null

const STATUS_POLL_MS = 5000

// 在 App 挂载时显式初始化用户信息（替代 store 模块顶层调用，避免 SSR/测试副作用）
onMounted(() => {
  appStore.initUser()
  // 同步批量处理任务状态与审核中数量，并每 5s 轮询（未登录时自动跳过）
  appStore.refreshBatchStatus()
  appStore.refreshAuditingCount()
  batchStatusTimer = setInterval(() => {
    appStore.refreshBatchStatus()
    appStore.refreshAuditingCount()
  }, STATUS_POLL_MS)
})

onUnmounted(() => {
  if (batchStatusTimer) clearInterval(batchStatusTimer)
})

// 登录态切换时立即刷新/清零，避免等下一轮轮询
watch(isLoggedIn, (loggedIn) => {
  if (loggedIn) {
    appStore.refreshBatchStatus()
    appStore.refreshAuditingCount()
  } else {
    auditingCount.value = 0
  }
})

const isLoginPage = computed(() => route.path === '/login')

// ---- 侧边栏折叠 ----
const isCollapsed = computed(() => appStore.sidebarCollapsed)

// ---- 全局搜索 ----
const globalSearch = ref('')
const searchResults = ref<any[]>([])
const searchLoading = ref(false)
const showSearchDropdown = ref(false)

let searchTimer: ReturnType<typeof setTimeout> | null = null

watch(globalSearch, (val) => {
  if (searchTimer) clearTimeout(searchTimer)
  if (!val.trim()) {
    searchResults.value = []
    showSearchDropdown.value = false
    return
  }
  searchTimer = setTimeout(async () => {
    searchLoading.value = true
    showSearchDropdown.value = true
    try {
      // 优先使用全局搜索 API
      const data: any = await apiGlobalSearch(val.trim(), 8)
      const results: any[] = []
      if (data.results) {
        for (const [type, items] of Object.entries(data.results)) {
          for (const item of (items as any[])) {
            results.push({ ...item, _type: type })
          }
        }
      }
      searchResults.value = results.slice(0, 10)
    } catch {
      // 回退到报告搜索
      try {
        const data = await listReports({ page: 1, pageSize: 10, fundCode: val.trim() })
        searchResults.value = (data.items || []).map((r: any) => ({
          id: r.id,
          title: `${r.fund?.name || '未知基金'} ${r.periodEnd || ''} ${r.reportType || ''}`,
          status: r.status,
          fundCode: r.fund?.code || '—',
          _type: 'report',
        }))
      } catch {
        searchResults.value = []
      }
    } finally {
      searchLoading.value = false
    }
  }, 300)
})

function goToResult(item: any) {
  globalSearch.value = ''
  showSearchDropdown.value = false
  router.push(`/audit?reportId=${item.id}`)
}

function handleSearchBlur() {
  setTimeout(() => { showSearchDropdown.value = false }, 200)
}

// ---- 用户下拉菜单 ----
const showUserMenu = ref(false)

function closeUserMenu() {
  setTimeout(() => { showUserMenu.value = false }, 150)
}

function handleLogout() {
  showUserMenu.value = false
  appStore.logout()
}

// ---- 修改密码弹窗 ----
const showChangePasswordModal = ref(false)
const passwordForm = ref({ oldPassword: '', newPassword: '', confirmPassword: '' })
const changingPassword = ref(false)
const toast: any = inject('toast')

function openChangePassword() {
  showUserMenu.value = false
  passwordForm.value = { oldPassword: '', newPassword: '', confirmPassword: '' }
  showChangePasswordModal.value = true
}

async function handleChangePassword() {
  const { oldPassword, newPassword, confirmPassword } = passwordForm.value
  if (!oldPassword || !newPassword || !confirmPassword) {
    toast?.error?.('请填写所有字段')
    return
  }
  if (newPassword.length < 6) {
    toast?.error?.('新密码长度不能少于6位')
    return
  }
  if (newPassword !== confirmPassword) {
    toast?.error?.('两次输入的新密码不一致')
    return
  }
  changingPassword.value = true
  try {
    await changePassword(oldPassword, newPassword)
    toast?.success?.('密码修改成功，请重新登录')
    showChangePasswordModal.value = false
    // 密码修改后强制重新登录
    appStore.logout()
  } catch (e: any) {
    toast?.error?.(e?.response?.data?.detail?.message || '密码修改失败')
  } finally {
    changingPassword.value = false
  }
}
</script>

<template>
  <ToastNotify>
  <!-- 登录页：全屏独立布局，不受全局 .app flex 布局影响 -->
  <div v-if="isLoginPage" class="login-layout">
    <router-view />
  </div>

  <!-- 主应用布局 -->
  <div v-else class="app">
    <!-- 左侧侧边栏 -->
    <aside
      class="sidebar"
      :class="{ collapsed: isCollapsed }"
    >
      <button
        class="sidebar-toggle"
        :class="{ collapsed: isCollapsed }"
        type="button"
        :aria-label="appStore.sidebarCollapsed ? '展开导航栏' : '折叠导航栏'"
        @click.stop="appStore.toggleSidebar"
      >
        <span class="toggle-icon">◀</span>
      </button>

      <div class="robot-brand">
        <div class="r-avatar">🤖</div>
        <div class="brand-text">
          <div class="r-name">审文 · 数字员工</div>
          <div class="r-sub">定期报告审核机器人</div>
          <div class="r-status">
            <span class="status-item" :title="batchRunning ? '批量处理流程监控任务运行中' : '批量处理流程监控任务已停止'">
              <span class="status-dot" :class="batchRunning ? 'status-dot-green-on' : 'status-dot-off'"></span>在线
            </span>
            <span class="status-item" :title="batchRunning ? '批量处理流程监控任务运行中' : '批量处理流程监控任务已停止'">
              <span class="status-dot" :class="batchRunning ? 'status-dot-off' : 'status-dot-red-on'"></span>离线
            </span>
          </div>
        </div>
      </div>
      <nav class="nav-menu">
        <router-link
          v-for="item in appStore.navItems"
          :key="item.name"
          :to="item.path"
          class="nav-item"
          :class="{ active: route.path === item.path, separator: item.name === 'admin' }"
          :title="isCollapsed ? item.title : ''"
        >
          <span class="icon">{{ item.icon }}</span>
          <span class="nav-title">{{ item.title }}</span>
          <span v-if="item.badge" class="nav-badge">{{ item.badge }}</span>
        </router-link>
      </nav>
      <div class="sidebar-footer">
        <div>🔒 内网安全环境</div>
        <div style="margin-top: 4px;">V1.1.0 Build 20260511</div>
      </div>
    </aside>

    <!-- 主区域 -->
    <div class="main">
      <!-- 顶部栏 -->
      <header class="header">
        <div class="header-left">
          <div class="breadcrumb"><span>{{ (route.meta.title as string) || '仪表盘' }}</span></div>
          <div class="robot-status-pill" @click="appStore.toggleRobotChat" title="点击与审文对话">
            <div class="dot-avatar">🤖</div>
            <div class="p-text">审文 <small>正在审核 {{ auditingCount }} 份</small></div>
          </div>
        </div>
        <div class="header-right">
          <div class="search-box">
            <input v-model="globalSearch" type="text" placeholder="搜索基金代码、报告名称..." @focus="globalSearch.trim() && (showSearchDropdown = true)" @blur="handleSearchBlur" />
            <div v-if="showSearchDropdown" class="search-dropdown">
              <div v-if="searchLoading" class="search-dropdown-item">搜索中...</div>
              <div v-else-if="searchResults.length === 0" class="search-dropdown-item">未找到相关报告</div>
              <template v-else>
                <div v-for="item in searchResults" :key="item.id" class="search-dropdown-item" @mousedown.prevent="goToResult(item)">
                  <span class="sdi-title">{{ item.title }}</span>
                  <span class="sdi-code">{{ item.fundCode }}</span>
                  <span class="tag tag-sm" :class="item.status === '审核完成' || item.status === '已完成' ? 'tag-success' : item.status === '审核中' ? 'tag-warning' : 'tag-info'">{{ item.status }}</span>
                </div>
              </template>
            </div>
          </div>
          <div class="user-info" @click="showUserMenu = !showUserMenu" tabindex="0" aria-label="用户菜单" @keydown.enter="showUserMenu = !showUserMenu" @blur="closeUserMenu" style="position: relative;">
            <div class="avatar">{{ appStore.currentUser?.displayName?.[0] || '?' }}</div>
            <div>
              <div class="user-name">{{ appStore.currentUser?.displayName || '未登录' }}</div>
              <div class="user-role">{{ appStore.currentUser?.role || '' }}</div>
            </div>
            <span class="user-menu-arrow" :class="{ open: showUserMenu }">▾</span>
            <!-- 用户下拉菜单 -->
            <div v-if="showUserMenu" class="user-dropdown">
              <div class="user-dropdown-header">
                <div class="user-dropdown-name">{{ appStore.currentUser?.displayName }}</div>
                <div class="user-dropdown-role">{{ appStore.currentUser?.username }} · {{ appStore.currentUser?.role }}</div>
              </div>
              <div class="user-dropdown-divider"></div>
              <button class="user-dropdown-item" @click="openChangePassword">🔑 修改密码</button>
              <button class="user-dropdown-item danger" @click="handleLogout">🚪 退出登录</button>
            </div>
          </div>
        </div>
      </header>

      <!-- 页面内容 -->
      <div class="content">
        <router-view />
      </div>
    </div>

    <!-- 审文悬浮组件 -->
    <RobotFab />
    <RobotChatPanel />

    <!-- 修改密码弹窗 -->
    <div v-if="showChangePasswordModal" class="modal-overlay active" @click.self="showChangePasswordModal = false">
      <div class="modal" style="width: 440px;">
        <div class="modal-header">🔑 修改密码</div>
        <div class="modal-body">
          <div class="form-row">
            <label class="form-label">原密码</label>
            <input v-model="passwordForm.oldPassword" type="password" class="form-input" placeholder="输入当前密码" />
          </div>
          <div class="form-row">
            <label class="form-label">新密码</label>
            <input v-model="passwordForm.newPassword" type="password" class="form-input" placeholder="至少6位" />
          </div>
          <div class="form-row">
            <label class="form-label">确认新密码</label>
            <input v-model="passwordForm.confirmPassword" type="password" class="form-input" placeholder="再次输入新密码" />
          </div>
        </div>
        <div class="modal-footer">
          <button class="btn" @click="showChangePasswordModal = false">取消</button>
          <button class="btn btn-primary" :disabled="changingPassword" @click="handleChangePassword">{{ changingPassword ? '修改中...' : '确认修改' }}</button>
        </div>
      </div>
    </div>
  </div>
  </ToastNotify>
</template>

<style scoped>
/* 登录页全屏布局 */
.login-layout {
  width: 100vw;
  height: 100vh;
}

.sidebar {
  width: var(--sidebar-width);
  background: var(--primary);
  color: white;
  display: flex;
  flex-direction: column;
  flex-shrink: 0;
  position: relative;
  transition: width 0.25s cubic-bezier(0.4, 0, 0.2, 1);
  overflow: visible;
}

.sidebar.collapsed {
  width: var(--sidebar-collapsed-width);
}

.sidebar-toggle {
  position: absolute;
  top: 18px;
  right: -12px;
  width: 24px;
  height: 24px;
  border-radius: 50%;
  background: white;
  color: var(--primary);
  border: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  box-shadow: var(--shadow-md);
  z-index: 101;
  padding: 0;
  transition: transform 0.25s ease, right 0.25s ease;
  font-size: 11px;
}

.sidebar-toggle:hover {
  background: #F8FAFC;
  transform: scale(1.1);
}

.sidebar-toggle .toggle-icon {
  display: inline-block;
  transition: transform 0.25s ease;
}

.sidebar.collapsed .sidebar-toggle .toggle-icon {
  transform: rotate(180deg);
}

.robot-brand {
  padding: 14px 16px;
  display: flex;
  align-items: center;
  gap: 10px;
  border-bottom: 1px solid rgba(255, 255, 255, 0.12);
  background: linear-gradient(135deg, rgba(99, 102, 241, 0.35), rgba(6, 182, 212, 0.25));
  transition: padding 0.25s cubic-bezier(0.4, 0, 0.2, 1);
}

.sidebar.collapsed .robot-brand {
  padding: 14px 0;
  justify-content: center;
}

.robot-brand .brand-text {
  transition: opacity 0.2s ease, width 0.25s ease;
  overflow: hidden;
  white-space: nowrap;
}

.sidebar.collapsed .robot-brand .brand-text {
  opacity: 0;
  width: 0;
  pointer-events: none;
}

.robot-brand .r-avatar {
  width: 42px;
  height: 42px;
  border-radius: 12px;
  background: linear-gradient(135deg, #A78BFA, #6366F1);
  display: flex;
  align-items: center;
  justify-content: center;
  font-size: 22px;
  flex-shrink: 0;
  box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.18), 0 0 14px rgba(167, 139, 250, 0.55);
  animation: robot-breath 3s ease-in-out infinite;
  position: relative;
}

.robot-brand .r-avatar::after {
  content: '';
  position: absolute;
  bottom: -2px;
  right: -2px;
  width: 10px;
  height: 10px;
  border-radius: 50%;
  background: #10B981;
  border: 2px solid var(--primary);
}

.robot-brand .r-name {
  font-size: 14px;
  font-weight: 600;
  color: white;
  line-height: 1.3;
}

.robot-brand .r-sub {
  font-size: 11px;
  color: #A5F3FC;
  margin-top: 3px;
}

.robot-brand .r-status {
  display: flex;
  gap: 12px;
  margin-top: 4px;
  font-size: 11px;
  color: #A5F3FC;
}

.robot-brand .status-item {
  display: inline-flex;
  align-items: center;
  gap: 4px;
}

.robot-brand .status-dot {
  width: 8px;
  height: 8px;
  border-radius: 50%;
  transition: background 0.25s ease, box-shadow 0.25s ease;
}

.robot-brand .status-dot-off {
  background: rgba(255, 255, 255, 0.3);
}

.robot-brand .status-dot-green-on {
  background: #10B981;
  box-shadow: 0 0 6px rgba(16, 185, 129, 0.9);
}

.robot-brand .status-dot-red-on {
  background: #EF4444;
  box-shadow: 0 0 6px rgba(239, 68, 68, 0.9);
}

@keyframes robot-breath {
  0%, 100% {
    box-shadow: 0 0 0 2px rgba(255, 255, 255, 0.18), 0 0 14px rgba(167, 139, 250, 0.55);
  }
  50% {
    box-shadow: 0 0 0 3px rgba(255, 255, 255, 0.24), 0 0 22px rgba(167, 139, 250, 0.9);
  }
}

.nav-menu {
  flex: 1;
  overflow-y: auto;
  padding: 8px 0;
}

.nav-item {
  padding: 10px 16px;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 10px;
  transition: background 0.2s, padding 0.25s cubic-bezier(0.4, 0, 0.2, 1);
  border-left: 3px solid transparent;
  color: white;
  text-decoration: none;
  position: relative;
}

.nav-item:hover {
  background: rgba(255, 255, 255, 0.1);
}

.nav-item.active {
  background: rgba(255, 255, 255, 0.15);
  border-left-color: white;
}

.nav-item.separator {
  margin-top: 8px;
  border-top: 1px solid rgba(255, 255, 255, 0.1);
  padding-top: 16px;
}

.nav-item .icon {
  width: 18px;
  text-align: center;
  font-size: 14px;
  flex-shrink: 0;
}

.nav-item .nav-title {
  transition: opacity 0.2s ease, width 0.25s ease;
  overflow: hidden;
  white-space: nowrap;
}

.sidebar.collapsed .nav-item {
  padding: 12px 0;
  justify-content: center;
}

.sidebar.collapsed .nav-item .nav-title,
.sidebar.collapsed .nav-item .nav-badge {
  opacity: 0;
  width: 0;
  pointer-events: none;
}

.sidebar.collapsed .nav-item.active {
  border-left-color: transparent;
  background: rgba(255, 255, 255, 0.2);
}

.nav-badge {
  margin-left: auto;
  background: var(--danger);
  color: white;
  font-size: 11px;
  padding: 1px 6px;
  border-radius: 10px;
  flex-shrink: 0;
}

.sidebar-footer {
  padding: 12px 16px;
  border-top: 1px solid rgba(255, 255, 255, 0.1);
  font-size: 11px;
  opacity: 0.7;
  transition: opacity 0.2s ease, height 0.25s ease, padding 0.25s ease;
  overflow: hidden;
  white-space: nowrap;
}

.sidebar.collapsed .sidebar-footer {
  opacity: 0;
  height: 0;
  padding: 0 16px;
  pointer-events: none;
}

.header {
  height: var(--header-height);
  background: var(--surface);
  border-bottom: 1px solid var(--border);
  display: flex;
  align-items: center;
  padding: 0 24px;
  justify-content: space-between;
  flex-shrink: 0;
}

.header-left {
  display: flex;
  align-items: center;
  gap: 16px;
}

.breadcrumb {
  color: var(--text-sub);
  font-size: 13px;
}

.robot-status-pill {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 4px 12px 4px 4px;
  background: linear-gradient(135deg, #EEF2FF, #ECFEFF);
  border: 1px solid #C7D2FE;
  border-radius: 20px;
  font-size: 12px;
  cursor: pointer;
  transition: all 0.2s;
}

.robot-status-pill:hover {
  border-color: var(--robot);
  transform: translateY(-1px);
  box-shadow: 0 4px 12px rgba(99, 102, 241, 0.2);
}

.robot-status-pill .dot-avatar {
  width: 26px;
  height: 26px;
  border-radius: 50%;
  background: linear-gradient(135deg, #A78BFA, #6366F1);
  display: flex;
  align-items: center;
  justify-content: center;
  color: white;
  font-size: 14px;
}

.robot-status-pill .p-text {
  color: var(--robot);
  font-weight: 500;
}

.robot-status-pill .p-text small {
  color: var(--text-sub);
  font-weight: 400;
  margin-left: 4px;
}

.header-right {
  display: flex;
  align-items: center;
  gap: 16px;
}

.search-box {
  position: relative;
}

.search-box input {
  width: 320px;
  padding: 6px 12px 6px 32px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  outline: none;
  font-family: inherit;
}

.search-box::before {
  content: '🔍';
  position: absolute;
  left: 10px;
  top: 50%;
  transform: translateY(-50%);
  font-size: 12px;
}

.user-info {
  display: flex;
  align-items: center;
  gap: 8px;
  cursor: pointer;
}

.avatar {
  width: 32px;
  height: 32px;
  border-radius: 50%;
  background: var(--primary-light);
  color: white;
  display: flex;
  align-items: center;
  justify-content: center;
  font-weight: 600;
  font-size: 13px;
}

.user-name {
  font-weight: 500;
  font-size: 13px;
}

.user-role {
  font-size: 11px;
  color: var(--text-sub);
}

.user-menu-arrow {
  font-size: 12px;
  color: var(--text-sub);
  transition: transform 0.2s;
  margin-left: 2px;
}

.user-menu-arrow.open {
  transform: rotate(180deg);
}

/* 搜索下拉 */
.search-box {
  position: relative;
}

.search-dropdown {
  position: absolute;
  top: 100%;
  left: 0;
  width: 360px;
  background: white;
  border: 1px solid var(--border);
  border-radius: 8px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.12);
  z-index: 1000;
  max-height: 320px;
  overflow-y: auto;
  margin-top: 4px;
}

.search-dropdown-item {
  display: flex;
  align-items: center;
  gap: 8px;
  padding: 10px 14px;
  font-size: 13px;
  cursor: pointer;
  border-bottom: 1px solid var(--border);
  transition: background 0.15s;
}

.search-dropdown-item:last-child {
  border-bottom: none;
}

.search-dropdown-item:hover {
  background: #F8FAFC;
}

.sdi-title {
  flex: 1;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

.sdi-code {
  font-family: 'SF Mono', 'Menlo', monospace;
  font-size: 11px;
  color: var(--text-sub);
}

.tag-sm {
  font-size: 10px;
  padding: 1px 6px;
}

/* 用户下拉菜单 */
.user-dropdown {
  position: absolute;
  top: 100%;
  right: 0;
  width: 220px;
  background: white;
  border: 1px solid var(--border);
  border-radius: 8px;
  box-shadow: 0 8px 24px rgba(0, 0, 0, 0.12);
  z-index: 1000;
  margin-top: 8px;
  overflow: hidden;
}

.user-dropdown-header {
  padding: 12px 14px;
}

.user-dropdown-name {
  font-weight: 600;
  font-size: 14px;
}

.user-dropdown-role {
  font-size: 11px;
  color: var(--text-sub);
  margin-top: 2px;
}

.user-dropdown-divider {
  border-top: 1px solid var(--border);
}

.user-dropdown-item {
  display: block;
  width: 100%;
  padding: 10px 14px;
  text-align: left;
  font-size: 13px;
  cursor: pointer;
  border: none;
  background: none;
  font-family: inherit;
  transition: background 0.15s;
}

.user-dropdown-item:hover {
  background: #F8FAFC;
}

.user-dropdown-item.danger {
  color: #DC2626;
}

.user-dropdown-item.danger:hover {
  background: #FEF2F2;
}

/* 弹窗 */
.modal-overlay {
  position: fixed;
  top: 0;
  left: 0;
  width: 100vw;
  height: 100vh;
  background: rgba(0, 0, 0, 0.4);
  display: none;
  align-items: center;
  justify-content: center;
  z-index: 2000;
}

.modal-overlay.active {
  display: flex;
}

.modal {
  background: white;
  border-radius: 12px;
  box-shadow: 0 20px 60px rgba(0, 0, 0, 0.2);
  overflow: hidden;
}

.modal-header {
  padding: 16px 20px;
  font-weight: 600;
  font-size: 16px;
  border-bottom: 1px solid var(--border);
}

.modal-body {
  padding: 20px;
}

.modal-footer {
  padding: 12px 20px;
  border-top: 1px solid var(--border);
  display: flex;
  justify-content: flex-end;
  gap: 8px;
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

.form-input {
  padding: 8px 12px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  outline: none;
  font-family: inherit;
}

.form-input:focus {
  border-color: var(--primary);
  box-shadow: 0 0 0 3px rgba(99, 102, 241, 0.1);
}

.btn {
  padding: 6px 14px;
  border: 1px solid var(--border);
  border-radius: 6px;
  font-size: 13px;
  cursor: pointer;
  background: white;
  font-family: inherit;
  transition: all 0.15s;
}

.btn:hover {
  background: #F8FAFC;
}

.btn-primary {
  background: var(--primary);
  color: white;
  border-color: var(--primary);
}

.btn-primary:hover:not(:disabled) {
  background: #4F46E5;
  border-color: #4F46E5;
}

.btn:disabled {
  opacity: 0.5;
  cursor: not-allowed;
}
</style>
