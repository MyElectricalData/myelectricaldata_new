import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { renderHook, act } from '@testing-library/react'
import { createElement, type ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { enedisApi } from '@/api/enedis'
import { useUnifiedDataFetch } from '../useUnifiedDataFetch'
import type { PDL } from '@/types/api'

// MED-185 : la page Production lit ['productionDaily' | 'productionDetail', <PDL de production>]. Pour un PDL de
// consommation qui a AUSSI la production et un lien vers un PDL de production, useUnifiedDataFetch écrivait sous
// le PDL sélectionné alors que la page (et PageHeader, le Bilan) lisaient sous le PDL lié. Ce test prouve la clé
// réellement écrite par l'écrivain, que le test de page (Production.lateFetch) remplace par un mock.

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
vi.mock('../useCacheBroadcast', () => ({ useCacheBroadcast: () => ({ broadcast: vi.fn(), subscribe: vi.fn() }) }))

const PROD = '99999999999991'
const CONSO = '12345678901234'

const pdl = (fields: Partial<PDL>) => ({ is_active: true, ...fields }) as unknown as PDL
const PROD_ONLY = pdl({ id: 'uuid-prod', usage_point_id: PROD, has_production: true, has_consumption: false })
const CONSO_LINKED = pdl({
  id: 'uuid-conso', usage_point_id: CONSO, has_consumption: true, has_production: false, linked_production_pdl_id: 'uuid-prod',
})
const CONSO_PROD_LINKED = pdl({
  id: 'uuid-conso', usage_point_id: CONSO, has_consumption: true, has_production: true, linked_production_pdl_id: 'uuid-prod',
})
const CONSO_PROD = pdl({ id: 'uuid-conso', usage_point_id: CONSO, has_consumption: true, has_production: true })

/** Une mesure de production à un point par jour, du 2026-11-29 au 2026-12-01 */
const measure = () => {
  const interval_reading = ['2026-11-29', '2026-11-30', '2026-12-01'].map((day) => ({
    value: '100',
    date: `${day} 12:00:00`,
    interval_length: 'PT30M',
  }))
  return {
    success: true,
    data: {
      meter_reading: {
        usage_point_id: PROD,
        start: interval_reading[0].date.slice(0, 10),
        end: '2026-12-01',
        reading_type: { unit: 'W', measurement_kind: 'PROD' },
        interval_reading,
      },
    },
  }
}

let queryClient: QueryClient

async function fetchProduction(selected: PDL, allPDLs: PDL[]) {
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: queryClient }, children)
  const { result } = renderHook(
    () => useUnifiedDataFetch({ selectedPDL: selected.usage_point_id, selectedPDLDetails: selected, allPDLs, pageContext: 'production' }),
    { wrapper },
  )
  await act(async () => {
    await result.current.fetchAllData()
    vi.advanceTimersByTime(2000)
  })
}

const productionKeys = () =>
  queryClient
    .getQueryCache()
    .findAll()
    .map((query) => query.queryKey)
    .filter((key) => key[0] === 'productionDaily' || key[0] === 'productionDetail')
    .map((key) => `${String(key[0])}:${String(key[1])}`)
    .sort()

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date(2026, 11, 2, 10, 0, 0))
  vi.clearAllMocks()
  vi.mocked(enedisApi.getProductionDaily).mockResolvedValue(measure() as never)
  vi.mocked(enedisApi.getProductionDetailBatch).mockResolvedValue(measure() as never)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('useUnifiedDataFetch : PDL sous lequel la production est écrite (MED-185)', () => {
  it('PDL de production seul : écrit sous son propre PDL', async () => {
    await fetchProduction(PROD_ONLY, [PROD_ONLY])

    expect(productionKeys()).toEqual([`productionDaily:${PROD}`, `productionDetail:${PROD}`])
  })

  it('PDL de consommation lié (sans production propre) : écrit sous le PDL de production lié', async () => {
    await fetchProduction(CONSO_LINKED, [CONSO_LINKED, PROD_ONLY])

    expect(productionKeys()).toEqual([`productionDaily:${PROD}`, `productionDetail:${PROD}`])
    expect(vi.mocked(enedisApi.getProductionDetailBatch).mock.calls[0][0]).toBe(PROD)
  })

  it('PDL de consommation avec production propre ET lien : écrit sous le PDL lié, celui que lit la page', async () => {
    await fetchProduction(CONSO_PROD_LINKED, [CONSO_PROD_LINKED, PROD_ONLY])

    expect(productionKeys()).toEqual([`productionDaily:${PROD}`, `productionDetail:${PROD}`])
    expect(vi.mocked(enedisApi.getProductionDaily).mock.calls[0][0]).toBe(PROD)
    expect(vi.mocked(enedisApi.getProductionDetailBatch).mock.calls[0][0]).toBe(PROD)
  })

  it('PDL de consommation avec production propre, sans lien : écrit sous son propre PDL', async () => {
    await fetchProduction(CONSO_PROD, [CONSO_PROD])

    expect(productionKeys()).toEqual([`productionDaily:${CONSO}`, `productionDetail:${CONSO}`])
  })

  it('lien vers un PDL absent de la liste, sans production propre : aucune récupération de production', async () => {
    await fetchProduction(CONSO_LINKED, [CONSO_LINKED])

    expect(enedisApi.getProductionDaily).not.toHaveBeenCalled()
    expect(enedisApi.getProductionDetailBatch).not.toHaveBeenCalled()
    expect(productionKeys()).toEqual([])
  })
})
