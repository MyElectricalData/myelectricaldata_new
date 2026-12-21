import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { apiClient } from '@/api/client'
import type { EnergyOffer } from '@/api/energy'
import type { APIResponse, EnedisMeasure, PDL } from '@/types/api'
import { buildMeasure } from '@/utils/enedisMeasure'
import { useConsumptionEuroCalcs } from '../useConsumptionEuroCalcs'

vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn() } }))

// Heures creuses saisonnières (#218, MED-146) sur la page Consommation (€) : seule l'offre HC/HP suit
// la saison ; Tempo garde les plages habituelles, Zen Flex la grille EDF (13h-18h, 20h-8h).
const PDL_ID = '12345678901234'
const TS = '2026-12-04T20:00:00Z'
const pdlDetails = {
  offpeak_hours: {
    ranges: ['22:00-06:00'],
    seasons: { since: '2026-11-01', winter: ['13:00-15:00'], summer: ['11:00-15:00'] },
  },
} as unknown as PDL
// Le 1er décembre (hiver) : 03:00, 14:00 et 23:00, 5 kWh chacun
const readings = ['03', '14', '23'].map(hour => ({ date: `2026-12-01T${hour}:00:00`, value: 5000 }))
const base = { provider_id: 'p', subscription_price: 0, power_kva: 6, is_active: true }

function renderCalcs(selectedOffer: EnergyOffer) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const measure = buildMeasure(readings, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' })
  const response: APIResponse<EnedisMeasure> = { success: true, data: measure, timestamp: TS }
  queryClient.setQueryData(['consumptionDetail', PDL_ID, 'lot'], response)
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  return renderHook(
    () => useConsumptionEuroCalcs({ selectedPDL: PDL_ID, selectedPDLDetails: pdlDetails, selectedOffer, hcHpCalculationTrigger: 0 }),
    { wrapper },
  )
}

beforeEach(() => {
  vi.mocked(apiClient.get).mockReset().mockImplementation(async (path) => {
    if (path === 'zen-flex/days') return { success: true, data: [{ date: '2026-12-01', day_type: 'ECO' }], timestamp: TS }
    // Le relevé de 03:00 appartient au jour Tempo du 30/11 (6 h-6 h) : sans sa couleur, il serait exclu (MED-273)
    if (path === 'tempo/days') {
      return { success: true, data: [{ date: '2026-11-30', color: 'BLUE' }, { date: '2026-12-01', color: 'BLUE' }], timestamp: TS }
    }
    throw new Error(`Chemin inattendu : ${path}`)
  })
})

describe('useConsumptionEuroCalcs : heures creuses saisonnières', () => {
  it('offre HC/HP : plages d hiver (13h-15h), pas les plages habituelles', () => {
    const { result } = renderCalcs({ ...base, id: 'hchp', name: 'HC HP', offer_type: 'HC_HP', hc_price: 0.1, hp_price: 0.2 } as EnergyOffer)
    const period = result.current.yearlyCosts[0]
    expect(period.hcKwh).toBeCloseTo(5) // 14:00
    expect(period.hpKwh).toBeCloseTo(10) // 03:00 et 23:00
  })

  it('offre Tempo : plages habituelles (22h-6h) toute l année', async () => {
    const { result } = renderCalcs({
      ...base, id: 'tempo', name: 'Tempo', offer_type: 'TEMPO',
      tempo_blue_hc: 0.1, tempo_blue_hp: 0.2, tempo_white_hc: 0.1, tempo_white_hp: 0.2, tempo_red_hc: 0.1, tempo_red_hp: 0.2,
    } as EnergyOffer)
    await waitFor(() => expect(result.current.yearlyCosts[0]?.hcKwh).toBeCloseTo(10)) // 03:00 et 23:00
    expect(result.current.yearlyCosts[0].hpKwh).toBeCloseTo(5)
  })

  it('offre Zen Flex : grille EDF, les saisons du contrat ne s appliquent pas', async () => {
    const { result } = renderCalcs({
      ...base, id: 'zen', name: 'Zen Week-End - Option Flex', offer_type: 'SEASONAL',
      hc_price_winter: 0.2, hp_price_winter: 0.7, hc_price_summer: 0.15, hp_price_summer: 0.2,
    } as EnergyOffer)
    await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith('zen-flex/days', expect.anything()))
    await waitFor(() => expect(result.current.yearlyCosts[0]?.hcKwh).toBeCloseTo(15)) // 03:00, 14:00, 23:00
    expect(result.current.yearlyCosts[0].hpKwh).toBeCloseTo(0)
  })
})
