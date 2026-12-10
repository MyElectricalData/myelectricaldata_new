import { apiClient } from './client'
import type { UserCreate, UserLogin, User, ClientCredentials, TokenResponse } from '@/types/api'

export const authApi = {
  signup: async (data: UserCreate) => {
    return apiClient.post<ClientCredentials>('accounts/signup', data)
  },

  login: async (data: UserLogin) => {
    return apiClient.post<TokenResponse>('accounts/login', data)
  },

  /**
   * Auto-login for client mode (local installation).
   * Creates a session cookie for the local user without credentials.
   */
  autoLogin: async () => {
    try {
      return await apiClient.post<User>('accounts/auto-login')
    } catch {
      return { success: false, data: null, error: { message: 'Auto-login failed' } }
    }
  },

  getMe: async () => {
    try {
      return await apiClient.get<User>('accounts/me')
    } catch {
      // 401 is expected when not logged in - return success: false instead of throwing
      return { success: false, data: null, error: { message: 'Not authenticated' } }
    }
  },

  getCredentials: async () => {
    return apiClient.get<ClientCredentials>('accounts/credentials')
  },

  deleteAccount: async () => {
    return apiClient.delete('accounts/me')
  },

  regenerateSecret: async () => {
    return apiClient.post<ClientCredentials>('accounts/regenerate-secret')
  },

  /**
   * Période d'analyse du mode client, persistée pour les exports Home Assistant, MQTT (MED-38) et VictoriaMetrics (MED-177).
   * Le backend la normalise (jour ramené au mois, date ignorée hors « custom »).
   */
  getAnalysisPeriod: async () => {
    return apiClient.get<{ analysis_period: { preset: string; custom_date: { day: number; month: number } | null } | null }>(
      'accounts/analysis-period',
    )
  },

  saveAnalysisPeriod: async (period: { preset: string; custom_date: { day: number; month: number } | null }) => {
    return apiClient.put<{ analysis_period: typeof period | null }>('accounts/analysis-period', period)
  },

    getUsageStats: async () => {
    return apiClient.get('accounts/usage-stats')
  },

  forgotPassword: async (email: string) => {
    return apiClient.post('accounts/forgot-password', { email })
  },

  resetPassword: async (token: string, new_password: string) => {
    return apiClient.post('accounts/reset-password', { token, new_password })
  },

  changePassword: async (old_password: string, new_password: string) => {
    return apiClient.post('accounts/update-password', { old_password, new_password })
  },

  toggleAdminSharing: async () => {
    return apiClient.post<{ admin_data_sharing: boolean; admin_data_sharing_enabled_at: string | null; message: string }>('accounts/toggle-admin-sharing')
  },
}
