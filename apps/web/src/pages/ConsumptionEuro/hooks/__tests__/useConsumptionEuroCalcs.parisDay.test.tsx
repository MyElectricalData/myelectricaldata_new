import type { ReactNode } from 'react'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { apiClient } from '@/api/client'
import type { EnergyOffer } from '@/api/energy'
import type { APIResponse, EnedisMeasure, MeasureReading, PDL } from '@/types/api'
import { buildMeasure } from '@/utils/enedisMeasure'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { useConsumptionEuroCalcs } from '../useConsumptionEuroCalcs'

vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn() } }))

// Revue MED-269 : un relevé horodaté en UTC (Z) dont le jour de Paris n'est pas le jour de la chaîne doit être
// rangé, pour les plages creuses comme pour les périodes et les mois, au jour de Paris.

const PDL_ID = '12345678901234'
const TS = '2026-12-21T12:00:00Z'
const hcHpOffer: EnergyOffer = {
  id: 'hchp', provider_id: 'p', name: 'HC HP', offer_type: 'HC_HP',
  subscription_price: 0, hc_price: 0.1, hp_price: 0.2,
}

function renderCalcs(readings: MeasureReading[], pdlDetails: PDL) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const measure = buildMeasure(readings, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' })
  const response: APIResponse<EnedisMeasure> = { success: true, data: measure, timestamp: TS }
  queryClient.setQueryData(['consumptionDetail', PDL_ID, 'lot'], response)
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  return renderHook(() => useConsumptionEuroCalcs({
    selectedPDL: PDL_ID, selectedPDLDetails: pdlDetails, selectedOffer: hcHpOffer, hcHpCalculationTrigger: 0,
  }), { wrapper })
}

declare const process: { env: { TZ?: string } }
let originalTZ: string | undefined
let originalPreset: ReturnType<typeof useDatePreferencesStore.getState>['preset']
beforeAll(() => {
  originalTZ = process.env.TZ
  process.env.TZ = 'UTC'
  originalPreset = useDatePreferencesStore.getState().preset
})

afterAll(() => {
  if (originalTZ === undefined) delete process.env.TZ
  else process.env.TZ = originalTZ
  useDatePreferencesStore.setState({ preset: originalPreset })
})

beforeEach(() => {
  vi.mocked(apiClient.get).mockReset()
})

describe('useConsumptionEuroCalcs : jour de Paris d’un relevé horodaté en UTC', () => {
  it('applique les plages creuses du jour de Paris (dimanche entièrement creux)', () => {
    useDatePreferencesStore.setState({ preset: 'rolling' })
    // Le 18/01/2026 est un dimanche ; 2026-01-17T23:30:00Z = dimanche 0 h 30 à Paris
    const { result } = renderCalcs([
      { date: '2026-01-17T23:30:00Z', value: 1000 },
      { date: '2026-01-17T12:00:00Z', value: 2000 },
    ], { offpeak_hours: { ranges: [], full_offpeak_weekdays: [6] } } as unknown as PDL)

    expect(result.current.yearlyCosts[0]).toMatchObject({ hcKwh: 1, hpKwh: 2 })
  })

  it('ne compte pas le 1er janvier de Paris dans l’année précédente', () => {
    useDatePreferencesStore.setState({ preset: 'calendar' })
    // 2025-12-31T23:30:00Z = 1er janvier 2026 à 0 h 30 à Paris
    const { result } = renderCalcs([
      { date: '2025-12-31T23:30:00Z', value: 1000 },
      { date: '2026-01-01T12:00:00Z', value: 2000 },
    ], { offpeak_hours: { ranges: ['22:00-06:00'] } } as unknown as PDL)

    const months = result.current.yearlyCosts.flatMap((year) => year.months.map((m) => `${year.year}:${m.month}`))
    expect(months).toEqual(['2026:2026-01'])
    expect(result.current.yearlyCosts[0]).toMatchObject({ totalKwh: 3, days: 1 })
  })
})
