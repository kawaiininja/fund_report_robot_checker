/**
 * 认证相关接口
 */
import client from './client'

export interface LoginResponse {
  accessToken: string
  refreshToken: string
  tokenType: string
  expiresIn: number
  user: {
    id: string
    username: string
    displayName: string
    role: string
  } | null
}

function mapLoginResponse(data: any): LoginResponse {
  return {
    accessToken: data.access_token,
    refreshToken: data.refresh_token,
    tokenType: data.token_type,
    expiresIn: data.expires_in,
    user: data.user
      ? {
          id: data.user.id,
          username: data.user.username,
          displayName: data.user.display_name,
          role: data.user.role,
        }
      : null,
  }
}

export async function login(username: string, password: string): Promise<LoginResponse> {
  const res = await client.post('/auth/login', { username, password })
  const mapped = mapLoginResponse(res.data)

  localStorage.setItem('access_token', mapped.accessToken)
  localStorage.setItem('refresh_token', mapped.refreshToken)

  return mapped
}

export async function refreshToken(refreshToken: string): Promise<LoginResponse | null> {
  try {
    const res = await client.post('/auth/refresh', { refresh_token: refreshToken })
    const data = res.data
    localStorage.setItem('access_token', data.access_token)
    localStorage.setItem('refresh_token', data.refresh_token)
    return mapLoginResponse(data)
  } catch {
    return null
  }
}

export async function register(username: string, password: string, displayName?: string, role?: string) {
  const res = await client.post('/auth/register', { username, password, display_name: displayName, role })
  return res.data
}

export async function getCurrentUser() {
  const res = await client.get('/auth/me')
  return res.data
}

export function logout() {
  localStorage.removeItem('access_token')
  localStorage.removeItem('refresh_token')
  window.location.href = '/login'
}

export async function changePassword(oldPassword: string, newPassword: string) {
  const res = await client.post('/auth/change-password', {
    old_password: oldPassword,
    new_password: newPassword,
  })
  return res.data
}
