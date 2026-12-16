import { defineStore } from 'pinia'
import { ref } from 'vue'
import { login as apiLogin, logout as apiLogout, getCurrentUser } from '@/api/auth'
import { listReports } from '@/api/report'
import { getScannerStatus } from '@/api/scanner'

interface NavItem {
  name: string
  path: string
  title: string
  icon: string
  badge?: number
}

interface CurrentUser {
  id: string
  username: string
  displayName: string
  role: string
}

export const useAppStore = defineStore('app', () => {
  const currentUser = ref<CurrentUser | null>(null)
  const isLoggedIn = ref(!!localStorage.getItem('access_token'))

  const navItems = ref<NavItem[]>([
    { name: 'Dashboard', path: '/dashboard', title: '首页仪表盘', icon: '📊' },
    { name: 'Reports', path: '/reports', title: '报告中心', icon: '📁' },
    { name: 'Audit', path: '/audit', title: '审核工作台', icon: '🔍' },
    { name: 'Issues', path: '/issues', title: '问题中心', icon: '⚠️' },
    { name: 'Docs', path: '/docs', title: '文档库', icon: '📚' },
    { name: 'Rules', path: '/rules', title: '规则引擎', icon: '📐' },
    { name: 'CapabilityCenter', path: '/capabilities', title: '能力中心', icon: '🧩' },
    { name: 'KnowledgeBase', path: '/knowledge-base', title: '知识库管理', icon: '🧠' },
    { name: 'Analytics', path: '/analytics', title: '统计分析', icon: '📈' },
    { name: 'Admin', path: '/admin', title: '系统管理', icon: '⚙️' },
  ])

  const robotChatOpen = ref(false)
  const robotPosition = ref<{ left: number; top: number } | null>(null)

  function toggleRobotChat() {
    robotChatOpen.value = !robotChatOpen.value
  }

  function updateRobotPosition(left: number, top: number) {
    robotPosition.value = { left, top }
  }

  // 批量处理流程监控任务运行状态（扫描器运行中 = 在线，已停止 = 离线）
  const batchRunning = ref(false)

  async function refreshBatchStatus() {
    if (!isLoggedIn.value) return
    try {
      const status = await getScannerStatus()
      batchRunning.value = status.running
    } catch {
      // 状态获取失败保持当前值
    }
  }

  // 顶部 pill：处理中报告数量（待提取 + 待审核 + 审核中）
  const AUDITING_STATUSES = '待提取,待审核,审核中'
  const auditingCount = ref(0)

  async function refreshAuditingCount() {
    if (!isLoggedIn.value) {
      auditingCount.value = 0
      return
    }
    try {
      const res = await listReports({ status: AUDITING_STATUSES, page: 1, pageSize: 1 })
      auditingCount.value = Number(res.total) || 0
    } catch {
      // 获取失败保持当前值
    }
  }

  // 侧边栏折叠
  const sidebarCollapsed = ref(false)

  function toggleSidebar() {
    sidebarCollapsed.value = !sidebarCollapsed.value
  }

  function setSidebarCollapsed(value: boolean) {
    sidebarCollapsed.value = value
  }

  function setUser(user: CurrentUser) {
    currentUser.value = user
    isLoggedIn.value = true
  }

  async function login(username: string, password: string) {
    const res = await apiLogin(username, password)
    if (res.user) {
      setUser({
        id: res.user.id,
        username: res.user.username,
        displayName: res.user.displayName,
        role: res.user.role,
      })
      void refreshBatchStatus()
      void refreshAuditingCount()
    }
    return res
  }

  let initUserPromise: Promise<void> | null = null

  function logout() {
    initUserPromise = null
    currentUser.value = null
    isLoggedIn.value = false
    auditingCount.value = 0
    batchRunning.value = false
    apiLogout()
  }

  async function initUser() {
    const token = localStorage.getItem('access_token')
    if (!token || currentUser.value) return
    if (initUserPromise) return initUserPromise
    let settled = false
    let pending: Promise<void> | null = null
    pending = (async () => {
      try {
        const data = await getCurrentUser()
        if (initUserPromise !== pending) return
        currentUser.value = {
          id: data.id,
          username: data.username,
          displayName: data.display_name,
          role: data.role,
        }
        isLoggedIn.value = true
        void refreshBatchStatus()
        void refreshAuditingCount()
      } catch {
        // token 可能过期，清除并跳转登录
        localStorage.removeItem('access_token')
        localStorage.removeItem('refresh_token')
        isLoggedIn.value = false
        auditingCount.value = 0
      } finally {
        settled = true
        if (initUserPromise === pending) {
          initUserPromise = null
        }
      }
    })()
    if (!settled) {
      initUserPromise = pending
    }
    return pending
  }

  return {
    currentUser,
    isLoggedIn,
    navItems,
    robotChatOpen,
    toggleRobotChat,
    setUser,
    login,
    logout,
    initUser,
    robotPosition,
    updateRobotPosition,
    batchRunning,
    refreshBatchStatus,
    auditingCount,
    refreshAuditingCount,
    sidebarCollapsed,
    toggleSidebar,
    setSidebarCollapsed,
  }
})
