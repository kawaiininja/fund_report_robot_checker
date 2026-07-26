import axios from 'axios'

const client = axios.create({
  baseURL: '/api',
  timeout: 30000,
  headers: {
    'Content-Type': 'application/json',
  },
})

// 请求拦截器：注入 JWT
client.interceptors.request.use((config) => {
  const token = localStorage.getItem('access_token')
  if (token) {
    config.headers.Authorization = `Bearer ${token}`
  }
  return config
})

// 响应拦截器：统一错误处理（含 Token 刷新并发队列）
let isRefreshing = false
let failedQueue: Array<{ resolve: (token: string) => void; reject: (error: unknown) => void }> = []

function processQueue(error: unknown, token: string | null = null) {
  failedQueue.forEach(({ resolve, reject }) => {
    if (error) {
      reject(error)
    } else {
      resolve(token!)
    }
  })
  failedQueue = []
}

function clearAuthAndRedirect() {
  localStorage.removeItem('access_token')
  localStorage.removeItem('refresh_token')
  window.location.href = '/login'
}

/** 刷新 access_token；多请求并发时共用一次 refresh。 */
export async function refreshAccessToken(): Promise<string | null> {
  const refreshToken = localStorage.getItem('refresh_token')
  if (!refreshToken) {
    clearAuthAndRedirect()
    return null
  }

  if (isRefreshing) {
    return new Promise((resolve, reject) => {
      failedQueue.push({
        resolve: (token: string) => resolve(token),
        reject,
      })
    })
  }

  isRefreshing = true
  try {
    const res = await axios.post('/api/auth/refresh', { refresh_token: refreshToken })
    const newAccessToken = res.data.access_token as string
    localStorage.setItem('access_token', newAccessToken)
    localStorage.setItem('refresh_token', res.data.refresh_token)
    processQueue(null, newAccessToken)
    return newAccessToken
  } catch (refreshError) {
    processQueue(refreshError, null)
    clearAuthAndRedirect()
    return null
  } finally {
    isRefreshing = false
  }
}

/**
 * 带 JWT 的 fetch（供 SSE / 原生 fetch 使用）。
 * 401 时刷新 token 并重试一次，行为对齐 axios 拦截器。
 */
export async function fetchWithAuth(
  input: RequestInfo | URL,
  init: RequestInit = {},
  retried = false,
): Promise<Response> {
  const headers = new Headers(init.headers)
  const token = localStorage.getItem('access_token')
  if (token) {
    headers.set('Authorization', `Bearer ${token}`)
  }

  const response = await fetch(input, { ...init, headers })

  if (response.status !== 401 || retried) {
    return response
  }

  const newToken = await refreshAccessToken()
  if (!newToken) {
    return response
  }

  return fetchWithAuth(input, init, true)
}

client.interceptors.response.use(
  (response) => response,
  async (error) => {
    const originalRequest = error.config

    // 登录请求的 401 是凭据错误，不触发 token 刷新/页面跳转，
    // 直接 reject 交由调用方（LoginView handleLogin 的 catch）显示错误提示
    if (error.response?.status === 401 && originalRequest?.url?.includes('/auth/login')) {
      return Promise.reject(error)
    }

    if (error.response?.status === 401 && !originalRequest._retry) {
      originalRequest._retry = true
      const newAccessToken = await refreshAccessToken()
      if (!newAccessToken) {
        return Promise.reject(error)
      }
      originalRequest.headers.Authorization = `Bearer ${newAccessToken}`
      return client(originalRequest)
    }

    return Promise.reject(error)
  }
)

export default client
