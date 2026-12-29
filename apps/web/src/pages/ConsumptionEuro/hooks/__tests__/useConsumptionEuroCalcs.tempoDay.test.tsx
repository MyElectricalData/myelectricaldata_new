import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { apiClient } from '@/api/client'
import type { EnergyOffer } from '@/api/energy'
import type { APIResponse, EnedisMeasure, MeasureReading, PDL } from '@/types/api'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { buildMeasure } from '@/utils/enedisMeasure'
import { useConsumptionEuroCalcs } from '../useConsumptionEuroCalcs'

vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn() } }))

const PDL_ID = '12345678901234'
const TS = '2026-12-21T12:00:00Z'
const pdlDetails = { offpeak_hours: { ranges: ['22:00-06:00'] } } as unknown as PDL
const tempoOffer: EnergyOffer = {
  id: 'tempo', provider_id: 'p', name: 'Tempo', offer_type: 'TEMPO', subscription_price: 0,
  tempo_blue_hc: 0.1, tempo_blue_hp: 0.2,
  tempo_white_hc: 0.3, tempo_white_hp: 0.4,
  tempo_red_hc: 1, tempo_red_hp: 2,
}

function renderCalcs(readings: MeasureReading[], details = pdlDetails) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const measure = buildMeasure(readings, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' })
  const response: APIResponse<EnedisMeasure> = { success: true, data: measure, timestamp: TS }
  queryClient.setQueryData(['consumptionDetail', PDL_ID, 'lot'], response)
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  return renderHook(() => useConsumptionEuroCalcs({
    selectedPDL: PDL_ID, selectedPDLDetails: details, selectedOffer: tempoOffer, hcHpCalculationTrigger: 0,
  }), { wrapper })
}

beforeEach(() => {
  vi.mocked(apiClient.get).mockReset().mockImplementation(async (path) => {
    if (path !== 'tempo/days') throw new Error(`Chemin inattendu : ${path}`)
    return {
      success: true, timestamp: TS,
      data: [
        { date: '2026-01-13', color: 'BLUE' },
        { date: '2026-01-14', color: 'RED' },
        { date: '2026-01-15', color: 'BLUE' },
      ],
    }
  })
})

describe('useConsumptionEuroCalcs : journée Tempo', () => {
  it('conserve le tarif rouge pendant la nuit après un jour Rouge, jusqu’à 6 h', async () => {
    const { result } = renderCalcs([
      { date: '2026-01-14T00:30:00', value: 4000 },
      { date: '2026-01-14T05:00:00', value: 8000 },
      { date: '2026-01-14T22:30:00', value: 1000 },
      { date: '2026-01-15T03:00:00', value: 2000 },
      { date: '2026-01-15T08:00:00', value: 16000 },
    ])

    await waitFor(() => {
      const period = result.current.yearlyCosts[0]
      expect(period.hcKwh).toBe(15)
      expect(period.hpKwh).toBe(16)
      expect(period.hpCost).toBeCloseTo(3.2)
      // Les deux premières mesures sont bleues, les deux suivantes sont rouges.
      expect(period.hcCost).toBeCloseTo(4.2)
    })
  })

  it('compte 22 h-6 h même quand le PDL a d’autres plages (MED-293, #294)', async () => {
    const { result } = renderCalcs([
      { date: '2026-01-14T06:30:00', value: 4000 },
      { date: '2026-01-14T22:30:00', value: 2000 },
    ], { offpeak_hours: { ranges: ['23:00-07:00'] } } as unknown as PDL)
    await waitFor(() => {
      expect(result.current.yearlyCosts[0].hcKwh).toBe(1)
      expect(result.current.yearlyCosts[0].hpKwh).toBe(2)
    })
  })

  it('demande les couleurs dès la veille du début de la période', async () => {
    const originalPreset = useDatePreferencesStore.getState().preset
    vi.useFakeTimers({ toFake: ['Date'] })
    try {
      vi.setSystemTime(new Date('2026-12-21T12:00:00Z'))
      useDatePreferencesStore.setState({ preset: 'rolling' })
      renderCalcs([
        { date: '2026-01-14T00:30:00', value: 4000 },
        { date: '2026-01-14T05:00:00', value: 8000 },
        { date: '2026-01-14T22:30:00', value: 1000 },
        { date: '2026-01-15T03:00:00', value: 2000 },
        { date: '2026-01-15T08:00:00', value: 16000 },
      ])
      await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith('tempo/days', {
        start_date: '2025-01-15', end_date: '2026-12-21',
      }))
    } finally {
      act(() => useDatePreferencesStore.setState({ preset: originalPreset }))
      vi.useRealTimers()
    }
  })
})
