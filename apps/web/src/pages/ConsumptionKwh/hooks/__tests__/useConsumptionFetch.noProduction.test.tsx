// MED-198 : prouve que la récupération de consommation ne lance pas de récupération de production.
import { it, expect, vi } from 'vitest'
import { renderHook, act } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import type { PDL } from '@/types/api'
import { enedisApi } from '@/api/enedis'
import { pdlApi } from '@/api/pdl'
import { useConsumptionFetch } from '../useConsumptionFetch'

vi.mock('@/api/enedis', () => ({ enedisApi: { getConsumptionDetailBatch: vi.fn(), getProductionDaily: vi.fn(), getProductionDetailBatch: vi.fn() } }))
vi.mock('@/api/pdl', () => ({ pdlApi: { list: vi.fn() } }))
vi.mock('@/api/admin', () => ({ adminApi: { clearAllConsumptionCache: vi.fn() } }))
vi.mock('@/stores/notificationStore', () => ({ toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), loading: vi.fn(), dismiss: vi.fn() } }))
const PROD = '99999999999991'
const CONSO = '12345678901234'
const pdl = (fields: Partial<PDL>) => ({ is_active: true, ...fields }) as unknown as PDL
const PROD_ONLY = pdl({ id: 'uuid-prod', usage_point_id: PROD, has_production: true, has_consumption: false })
const CONSO_LINKED = pdl({ id: 'uuid-conso', usage_point_id: CONSO, has_consumption: true, has_production: false, linked_production_pdl_id: 'uuid-prod' })

it('ne récupère pas la production du PDL lié', async () => {
  vi.mocked(pdlApi.list).mockResolvedValue([PROD_ONLY, CONSO_LINKED] as never)
  vi.mocked(enedisApi.getConsumptionDetailBatch).mockResolvedValue({ success: false } as never)
  vi.mocked(enedisApi.getProductionDaily).mockResolvedValue({ success: false } as never)
  vi.mocked(enedisApi.getProductionDetailBatch).mockResolvedValue({ success: false } as never)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  // Liste des PDL déjà en cache, comme après la page d'accueil : l'ancienne branche production y trouvait le PDL lié
  client.setQueryData(['pdls'], [PROD_ONLY, CONSO_LINKED])
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useConsumptionFetch({
    selectedPDL: CONSO, selectedPDLDetails: CONSO_LINKED,
    setDateRange: vi.fn(), setIsChartSectionExpanded: vi.fn(), setIsDetailSectionExpanded: vi.fn(),
    setIsStatsSectionExpanded: vi.fn(), setIsPowerSectionExpanded: vi.fn(), setHcHpCalculationComplete: vi.fn(),
    setDailyLoadingComplete: vi.fn(), setPowerLoadingComplete: vi.fn(), setAllLoadingComplete: vi.fn(),
    setIsLoadingDetailed: vi.fn(), setLoadingProgress: vi.fn(), setHcHpCalculationTrigger: vi.fn(),
  }), { wrapper })
  await act(async () => { await result.current.fetchConsumptionData() })
  expect.soft(enedisApi.getProductionDaily).not.toHaveBeenCalled()
  expect.soft(enedisApi.getProductionDetailBatch).not.toHaveBeenCalled()
})
