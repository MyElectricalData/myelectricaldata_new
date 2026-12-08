import { apiClient } from './client'
import type { ZenFlexDay, ZenFlexDayType } from '@/utils/zenFlex'

export type { ZenFlexDay, ZenFlexDayType }

export interface ZenFlexToday {
  today: { date: string; day_type: ZenFlexDayType | null }
  tomorrow: { date: string; day_type: ZenFlexDayType | null }
}

export const zenFlexApi = {
  // Calendrier (bornes incluses, YYYY-MM-DD) ; un jour absent est inconnu, jamais Éco par défaut
  getDays: async (start?: string, end?: string) => {
    const params: Record<string, string> = {}
    if (start) params.start = start
    if (end) params.end = end
    return apiClient.get<ZenFlexDay[]>('zen-flex/days', params)
  },

  // Type du jour et du lendemain (null si inconnu)
  getToday: async () => {
    return apiClient.get<ZenFlexToday>('zen-flex/today')
  },
}

// Options de requête partagées (ConsumptionEuro, page calendrier) : les jours passés ne changent plus
export const zenFlexDaysQueryOptions = (start?: string, end?: string) => ({
  queryKey: ['zen-flex-days', start ?? null, end ?? null] as const,
  queryFn: () => zenFlexApi.getDays(start, end),
  staleTime: 60 * 60 * 1000,
})
