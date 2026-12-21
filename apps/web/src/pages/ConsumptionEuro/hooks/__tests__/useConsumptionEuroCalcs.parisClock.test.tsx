import type { ReactNode } from 'react'
import { afterAll, beforeAll, beforeEach, describe, expect, it, vi } from 'vitest'
import { renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { apiClient } from '@/api/client'
import type { EnergyOffer } from '@/api/energy'
import type { APIResponse, EnedisMeasure, MeasureReading, PDL } from '@/types/api'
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

function renderCalcs(readings: MeasureReading[], selectedOffer: EnergyOffer) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const measure = buildMeasure(readings, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' })
  const response: APIResponse<EnedisMeasure> = { success: true, data: measure, timestamp: TS }
  queryClient.setQueryData(['consumptionDetail', PDL_ID, 'lot'], response)
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  return renderHook(() => useConsumptionEuroCalcs({
    selectedPDL: PDL_ID, selectedPDLDetails: pdlDetails, selectedOffer, hcHpCalculationTrigger: 0,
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

declare const process: { env: { TZ?: string } }
let originalTZ: string | undefined
beforeAll(() => {
  // Un navigateur hors de Paris lit une autre heure locale. Node relit TZ à l’affectation.
  originalTZ = process.env.TZ
  process.env.TZ = 'UTC'
})

afterAll(() => {
  if (originalTZ === undefined) delete process.env.TZ
  else process.env.TZ = originalTZ
})

describe('useConsumptionEuroCalcs : heure de Paris depuis un navigateur en UTC', () => {
  it('répartit les kWh en HC et HP selon l’heure de Paris', () => {
    const { result } = renderCalcs([
      { date: '2026-01-15T22:30:00+01:00', value: 1000 },
      { date: '2026-01-15T06:30:00+01:00', value: 2000 },
      { date: '2026-01-15T05:30:00+01:00', value: 4000 },
    ], {
      id: 'hchp', provider_id: 'p', name: 'HC HP', offer_type: 'HC_HP',
      subscription_price: 0, hc_price: 0.1, hp_price: 0.2,
    })

    expect(result.current.yearlyCosts[0]).toMatchObject({ hcKwh: 5, hpKwh: 2 })
  })

  it('facture le relevé de 3 h avec décalage explicite en heures creuses du jour rouge précédent', async () => {
    const { result } = renderCalcs([
      { date: '2026-01-15T03:00:00+01:00', value: 2000 },
    ], tempoOffer)

    await waitFor(() => expect(result.current.yearlyCosts[0].hcCost).toBeCloseTo(2))
  })
})
