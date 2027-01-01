import { apiClient } from './client'
import type { AdminPasswordLink, AdminUserCreate } from '@/types/api'

export const adminApi = {
  listUsers: async () => {
    return apiClient.get('admin/users')
  },

  getUserStats: async () => {
    return apiClient.get('admin/users/stats')
  },

  createUser: async (data: AdminUserCreate) => {
    return apiClient.post<AdminPasswordLink>('admin/users', data)
  },

  toggleUserStatus: async (userId: string) => {
    return apiClient.post(`admin/users/${userId}/toggle-status`)
  },

  deleteUser: async (userId: string) => {
    return apiClient.delete(`admin/users/${userId}`)
  },

  resetUserPassword: async (userId: string) => {
    return apiClient.post<AdminPasswordLink>(`admin/users/${userId}/reset-password`)
  },

  resetUserQuota: async (userId: string) => {
    return apiClient.post(`admin/users/${userId}/reset-quota`)
  },

  clearUserCache: async (userId: string) => {
    return apiClient.delete(`admin/users/${userId}/clear-cache`)
  },

  clearUserBlacklist: async (userId: string) => {
    return apiClient.delete(`admin/users/${userId}/clear-blacklist`)
  },

  clearAllConsumptionCache: async () => {
    return apiClient.delete('admin/cache/consumption/clear-all')
  },

  clearAllProductionCache: async () => {
    return apiClient.delete('admin/cache/production/clear-all')
  },

  clearAllCache: async () => {
    return apiClient.delete('admin/cache/clear-all')
  },

  toggleUserDebugMode: async (userId: string) => {
    return apiClient.post(`admin/users/${userId}/toggle-debug`)
  },

  // MED-249 : client_days restreint la répartition des clients à ceux vus dans la fenêtre (onglet Statistiques)
  getGlobalStats: async (params?: { client_days?: number }) => {
    return apiClient.get('admin/stats', params)
  },

  // MED-249 : comptes vus par jour et par version pour une famille d'outil
  getClientVersionsHistory: async (family: string, days: number) => {
    return apiClient.get('admin/client-versions/history', { family, days })
  },

  getLogs: async (level?: string, limit?: number, offset?: number) => {
    const params: Record<string, string | number> = {}
    if (level) params.level = level
    if (limit) params.limit = limit
    if (offset !== undefined) params.offset = offset
    return apiClient.get('admin/logs', params)
  },

  clearLogs: async (level?: string) => {
    const params: Record<string, string> = {}
    if (level) params.level = level
    return apiClient.delete('admin/logs/clear', params)
  },

  // Admin Data Sharing - Access user data when sharing is enabled
  getSharedPdls: async (userId: string) => {
    return apiClient.get(`admin/users/${userId}/shared-pdls`)
  },

  // Get all shared PDLs from all users with data sharing enabled (for admin PDL selector)
  getAllSharedPdls: async () => {
    return apiClient.get('admin/shared-pdls')
  },

  getSharedCacheData: async (
    userId: string,
    pdlId: string,
    dataType: 'consumption' | 'production' | 'contract' = 'consumption',
    startDate?: string,
    endDate?: string
  ) => {
    const params: Record<string, string> = { data_type: dataType }
    if (startDate) params.start_date = startDate
    if (endDate) params.end_date = endDate
    return apiClient.get(`admin/users/${userId}/shared-cache/${pdlId}`, params)
  },

  getCacheStats: async (userId: string) => {
    return apiClient.get(`admin/users/${userId}/cache-stats`)
  },

  // Fetch fresh data from Enedis for a user (requires data sharing enabled)
  fetchEnedisData: async (
    userId: string,
    pdlId: string,
    dataType: 'consumption' | 'production',
    startDate: string,
    endDate: string
  ) => {
    const params: Record<string, string> = {
      data_type: dataType,
      start_date: startDate,
      end_date: endDate,
    }
    return apiClient.post(`admin/users/${userId}/fetch-enedis/${pdlId}`, undefined, params)
  },
}

export const getAdminLogs = async (level?: string, limit?: number, offset?: number) => {
  const response = await adminApi.getLogs(level, limit, offset)
  return response.data
}
