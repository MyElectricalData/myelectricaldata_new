import { apiClient } from './client'
import type { EjpDay } from '@/utils/ejp'

export const ejpApi = {
  // Calendrier entier (novembre 2019 à aujourd'hui, défauts de l'API) ; un jour d'hiver absent est inconnu
  getDays: async () => apiClient.get<EjpDay[]>('ejp/days'),
}

// Options de requête partagées (pages Consommation kWh et Euro) : les jours passés ne changent plus
export const ejpDaysQueryOptions = () => ({
  queryKey: ['ejp-days'] as const,
  queryFn: () => ejpApi.getDays(),
  staleTime: 60 * 60 * 1000,
})
