import type { ReactNode } from 'react'
import { beforeEach, describe, expect, it, vi } from 'vitest'
import { renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { apiClient } from '@/api/client'
import type { EnergyOffer } from '@/api/energy'
import type { APIResponse, EnedisMeasure } from '@/types/api'
import { buildMeasure } from '@/utils/enedisMeasure'
import { useConsumptionEuroCalcs } from '../useConsumptionEuroCalcs'

vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn() } }))

const PDL = '12345678901234'
const TS = '2026-12-04T20:00:00Z'
const offer: EnergyOffer = {
  id: 'zen-flex', provider_id: 'edf', name: 'Zen Week-End - Option Flex', offer_type: 'SEASONAL',
  subscription_price: 0, power_kva: 6, is_active: true,
  hc_price_winter: 0.2142, hp_price_winter: 0.7467, hc_price_summer: 0.1595, hp_price_summer: 0.2142,
}
const calendar = [
  { date: '2026-12-01', day_type: 'ECO' },
  { date: '2026-12-02', day_type: 'SOBRIETE' },
  { date: '2026-12-03', day_type: 'BONUS' },
]
const readings = ['01', '02', '03', '04'].flatMap(day => [
  { date: `2026-12-${day}T14:00:00`, value: 5000 },
  { date: `2026-12-${day}T19:00:00`, value: 5000 },
])

function renderCalcs(selectedOffer: EnergyOffer, points = readings) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const measure = buildMeasure(points, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' })
  const response: APIResponse<EnedisMeasure> = { success: true, data: measure, timestamp: '2026-12-04T20:00:00Z' }
  queryClient.setQueryData(['consumptionDetail', PDL, 'lot'], response)
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  return renderHook(() => useConsumptionEuroCalcs({ selectedPDL: PDL, selectedPDLDetails: undefined, selectedOffer, hcHpCalculationTrigger: 0 }), { wrapper })
}

beforeEach(() => {
  vi.mocked(apiClient.get).mockReset().mockImplementation(async (path) => {
    if (path === 'zen-flex/days') return { success: true, data: calendar, timestamp: TS }
    if (path === 'tempo/days') return { success: true, data: [], timestamp: TS }
    throw new Error(`Chemin inattendu : ${path}`)
  })
})

const expectedCost = 3 * (5 * 0.1595 + 5 * 0.2142) + (5 * 0.2142 + 5 * 0.7467)

describe('useConsumptionEuroCalcs : Zen Flex', () => {
  it('utilise le calendrier et la grille EDF, et compte les jours inconnus', async () => {
    const { result } = renderCalcs(offer)
    await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith('zen-flex/days', expect.anything()))
    await waitFor(() => expect(result.current.yearlyCosts[0].consumptionCost).toBeCloseTo(expectedCost, 6))
    const period = result.current.yearlyCosts[0] as typeof result.current.yearlyCosts[number] & { zenFlexUnknownDays?: number }
    expect(period.hcKwh).toBe(20)
    expect(period.hpKwh).toBe(20)
    expect(period.zenFlexUnknownDays).toBe(1)
  })

  it('conserve les heures du contrat pour une offre HC_HP ordinaire', () => {
    const { result } = renderCalcs({ ...offer, name: 'HC HP', offer_type: 'HC_HP', hc_price: 0.1, hp_price: 0.2 })
    const period = result.current.yearlyCosts[0] as typeof result.current.yearlyCosts[number] & { zenFlexUnknownDays?: number }
    expect(period.hcKwh).toBe(0)
    expect(period.hpKwh).toBe(40)
    expect(period.consumptionCost).toBeCloseTo(8, 6)
    expect(period.zenFlexUnknownDays).toBeUndefined()
  })

  it('calcule les mêmes coûts lorsque les saisons sont inversées', async () => {
    const { result } = renderCalcs({ ...offer, hc_price_winter: 0.1595, hp_price_winter: 0.2142, hc_price_summer: 0.2142, hp_price_summer: 0.7467 })
    await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith('zen-flex/days', expect.anything()))
    await waitFor(() => expect(result.current.yearlyCosts[0].consumptionCost).toBeCloseTo(expectedCost, 6))
  })

  it('rattache minuit trente au jour civil du relevé', async () => {
    vi.mocked(apiClient.get).mockResolvedValue({ success: true, data: [{ date: '2026-12-04', day_type: 'ECO' }, { date: '2026-12-05', day_type: 'SOBRIETE' }], timestamp: TS })
    const { result } = renderCalcs(offer, [{ date: '2026-12-05T00:30:00', value: 5000 }])
    await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith('zen-flex/days', expect.anything()))
    await waitFor(() => expect(result.current.yearlyCosts[0].consumptionCost).toBeCloseTo(5 * 0.2142, 6))
  })

  it("demande le calendrier entier, sans borne liée à la date du jour", async () => {
    renderCalcs(offer)
    await waitFor(() => expect(apiClient.get).toHaveBeenCalledWith('zen-flex/days', expect.anything()))
    const call = vi.mocked(apiClient.get).mock.calls.find(([path]) => path === 'zen-flex/days')
    expect(call?.[1] ?? {}).toEqual({})
  })

  it('ne demande pas le calendrier pour une offre saisonnière ordinaire', () => {
    renderCalcs({ ...offer, name: 'Offre saisonnière' })
    expect(vi.mocked(apiClient.get).mock.calls.some(([path]) => path === 'zen-flex/days')).toBe(false)
  })
})
