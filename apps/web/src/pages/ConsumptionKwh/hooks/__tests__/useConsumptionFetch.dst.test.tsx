import { describe, it, expect, vi, afterEach } from 'vitest'
import { renderHook, act } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { ReactNode } from 'react'
import type { PDL } from '@/types/api'
import { enedisApi } from '@/api/enedis'
import { getReadings } from '@/utils/enedisMeasure'
import { useConsumptionFetch } from '../useConsumptionFetch'

vi.mock('@/api/enedis', () => ({ enedisApi: { getConsumptionDetailBatch: vi.fn(), getProductionDaily: vi.fn(), getProductionDetailBatch: vi.fn() } }))
vi.mock('@/api/pdl', () => ({ pdlApi: { list: vi.fn() } }))
vi.mock('@/api/admin', () => ({ adminApi: { clearAllConsumptionCache: vi.fn() } }))
vi.mock('@/stores/notificationStore', () => ({ toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), loading: vi.fn(), dismiss: vi.fn() } }))

const PRM = '12345678901234'
const pdl = { id: 'p1', usage_point_id: PRM, is_active: true, has_consumption: true, has_production: false } as PDL
const jour = '2025-10-26'
const creneaux = Array.from({ length: 48 }, (_, i) => i)
const demiHeures = [...creneaux.slice(0, 6), 4, 5, ...creneaux.slice(6)]
const interval_reading = demiHeures.map((creneau, i) => {
  const heure = String(Math.floor(creneau / 2)).padStart(2, '0')
  const minute = creneau % 2 === 0 ? '00' : '30'
  return { date: `${jour} ${heure}:${minute}:00`, value: String(100 + i), interval_length: 'PT30M' }
})
const compteur = {
  usage_point_id: PRM, start: jour, end: jour,
  reading_type: { unit: 'W', measurement_kind: 'CONS' }, interval_reading,
}

describe('Cache de consommation de la page kWh', () => {
  afterEach(() => { vi.useRealTimers() })

  it('écrit les 50 relevés du passage à l’heure d’hiver', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(2025, 9, 27, 12))
    vi.mocked(enedisApi.getConsumptionDetailBatch).mockResolvedValue({
      success: true, data: { meter_reading: compteur },
    } as never)
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    client.setQueryData(['pdls'], [pdl])
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
    const { result } = renderHook(() => useConsumptionFetch({
      selectedPDL: PRM, selectedPDLDetails: pdl,
      setDateRange: vi.fn(), setIsChartSectionExpanded: vi.fn(), setIsDetailSectionExpanded: vi.fn(),
      setIsStatsSectionExpanded: vi.fn(), setIsPowerSectionExpanded: vi.fn(), setHcHpCalculationComplete: vi.fn(),
      setDailyLoadingComplete: vi.fn(), setPowerLoadingComplete: vi.fn(), setAllLoadingComplete: vi.fn(),
      setIsLoadingDetailed: vi.fn(), setLoadingProgress: vi.fn(), setHcHpCalculationTrigger: vi.fn(),
    }), { wrapper })

    await act(async () => {
      await result.current.fetchConsumptionData()
      vi.advanceTimersByTime(2000)
    })
    const cache = client.getQueryData<{ data: unknown }>(['consumptionDetail', PRM])
    expect(cache).toBeDefined()
    const points = getReadings(cache?.data)
    expect(points).toHaveLength(50)
    expect(points.filter(point => point.date === '2025-10-26 02:00:00')).toHaveLength(2)
  })
})
