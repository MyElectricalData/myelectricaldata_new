import { useEffect, useState } from 'react'
import { useQueryClient, type QueryClient } from '@tanstack/react-query'
import type { APIResponse, EnedisMeasure } from '@/types/api'

export type ConsumptionDetailResponse = APIResponse<EnedisMeasure> | null | undefined

// Toutes les requêtes ['consumptionDetail', pdl, ...] du cache (préfixe, comme le calcul des coûts)
const readDetailResponses = (queryClient: QueryClient, pdl: string | null): ConsumptionDetailResponse[] => {
  if (!pdl) return []
  return queryClient
    .getQueryCache()
    .findAll({ queryKey: ['consumptionDetail', pdl], exact: false })
    .map((query) => query.state.data as ConsumptionDetailResponse)
}

// Garde l'instantané précédent si aucune donnée n'a changé (début de fetch, invalidation) : pas de recalcul inutile
const sameResponses = (a: ConsumptionDetailResponse[], b: ConsumptionDetailResponse[]) =>
  a.length === b.length && a.every((response, i) => response === b[i])

/**
 * Relevés détaillés du PDL présents dans le cache React Query, tenus à jour par un abonnement au cache
 * (MED-181). Remplace le sondage de 5 s de la page : un « Récupérer » lancé n'importe quand, et chaque lot
 * d'une récupération progressive, renvoient un nouvel instantané ; un removeQueries le vide.
 */
export function useConsumptionDetailCache(pdl: string | null): ConsumptionDetailResponse[] {
  const queryClient = useQueryClient()
  const [responses, setResponses] = useState<ConsumptionDetailResponse[]>(() => readDetailResponses(queryClient, pdl))

  useEffect(() => {
    const refresh = () => {
      const next = readDetailResponses(queryClient, pdl)
      setResponses((prev) => (sameResponses(prev, next) ? prev : next))
    }
    // S'abonner AVANT de lire : un lot écrit entre la lecture et l'abonnement serait perdu
    const unsubscribe = queryClient.getQueryCache().subscribe((event) => {
      if (event.type !== 'updated' && event.type !== 'removed') return
      const key = event.query.queryKey
      if (key[0] !== 'consumptionDetail' || key[1] !== pdl) return
      refresh()
    })
    refresh()
    return unsubscribe
  }, [queryClient, pdl])

  return responses
}
