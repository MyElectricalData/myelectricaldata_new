import { describe, it, expect, vi, afterEach } from 'vitest'
import { renderHook, act } from '@testing-library/react'
import { createElement, type ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { enedisApi } from '@/api/enedis'
import { getReadings } from '@/utils/enedisMeasure'
import { useUnifiedDataFetch } from '../useUnifiedDataFetch'
import type { PDL } from '@/types/api'

vi.mock('@/api/enedis', () => ({
  enedisApi: {
    getConsumptionDaily: vi.fn(),
    getMaxPower: vi.fn(),
    getConsumptionDetailBatch: vi.fn(),
    getProductionDaily: vi.fn(),
    getProductionDetailBatch: vi.fn(),
  },
}))
vi.mock('@/stores/notificationStore', () => ({
  toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn(), loading: vi.fn(() => 'id'), dismiss: vi.fn() },
}))
vi.mock('@/utils/localSyncStatus', () => ({ loadLocalSyncStatus: vi.fn().mockResolvedValue(null) }))
const broadcast = vi.fn()
vi.mock('../useCacheBroadcast', () => ({ useCacheBroadcast: () => ({ broadcast, subscribe: vi.fn() }) }))

const PRM = '12345678901234'
const consoPdl = { id: 'p1', usage_point_id: PRM, has_consumption: true, has_production: false, is_active: true } as unknown as PDL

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

describe('Cache de consommation du chargement unifié', () => {
  afterEach(() => { vi.useRealTimers() })

  it('écrit les 50 relevés du passage à l’heure d’hiver', async () => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date(2025, 9, 27, 12))
    const quotidien = { success: true, data: { meter_reading: { ...compteur, interval_reading: [interval_reading[0]] } } }
    vi.mocked(enedisApi.getConsumptionDaily).mockResolvedValue(quotidien as never)
    vi.mocked(enedisApi.getMaxPower).mockResolvedValue(quotidien as never)
    vi.mocked(enedisApi.getConsumptionDetailBatch).mockResolvedValue({
      success: true, data: { meter_reading: compteur },
    } as never)

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
    const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client }, children)
    const { result } = renderHook(() => useUnifiedDataFetch({
      selectedPDL: PRM, selectedPDLDetails: consoPdl, allPDLs: [consoPdl], pageContext: 'consumption',
    }), { wrapper })

    await act(async () => {
      await result.current.fetchAllData()
      vi.advanceTimersByTime(2000)
    })
    const cache = client.getQueryData<{ data: unknown }>(['consumptionDetail', PRM])
    expect(cache).toBeDefined()
    const points = getReadings(cache?.data)
    expect(points).toHaveLength(50)
    expect(points.filter(point => point.date === '2025-10-26 02:00:00')).toHaveLength(2)
  })
})
