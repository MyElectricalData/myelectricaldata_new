import { useDetailCache, type DetailCacheResponse } from '@/hooks/useDetailCache'

export type ConsumptionDetailResponse = DetailCacheResponse

/** Relevés détaillés de consommation du PDL dans le cache React Query, suivis par abonnement (MED-181). */
export const useConsumptionDetailCache = (pdl: string | null): ConsumptionDetailResponse[] =>
  useDetailCache('consumptionDetail', pdl)
