import type { ReactNode } from 'react'
import { afterEach, beforeEach, expect, it, vi } from 'vitest'
import { act, renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { apiClient } from '@/api/client'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import type { PDL } from '@/types/api'
import { buildMeasure } from '@/utils/enedisMeasure'
import { offpeakConfigResolver } from '@/utils/offpeakHours'
import { consumptionPointsFromMeasures } from '@/utils/simulatorReadings'
import { computeWeekendCost } from '@/utils/simulatorWeekend'
import type { SelectedOfferWithProvider } from '../../types/euro.types'
import { useConsumptionEuroCalcs } from '../useConsumptionEuroCalcs'

vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn() } }))

const PDL_ID = '12345678901234'
const TS = '2026-12-30T12:00:00Z'
const originalPreset = useDatePreferencesStore.getState().preset
const compteur = {
  ranges: ['22:00-06:00'],
  seasons: { since: '2026-05-01', winter: ['22:00-06:00'], summer: ['02:00-06:00', '12:00-16:00'] },
}

function jours(debut: string, fin: string) {
  const resultat: string[] = []
  for (const date = new Date(debut); date <= new Date(fin); date.setUTCDate(date.getUTCDate() + 1)) {
    resultat.push(date.toISOString().slice(0, 10))
  }
  return resultat
}

// Courbe d'un an, irrégulière dans la journée et dans l'année, sans l'heure répétée du 25 octobre ni celle de
// 2 h le 29 mars, qui n'existe pas à Paris
const releves = jours('2025-12-30', '2026-12-29').flatMap((jour, j) => Array.from({ length: 48 }, (_, i) => ({
  date: `${jour}T${String(i >> 1).padStart(2, '0')}:${i % 2 ? '30' : '00'}:00`,
  value: 200 + ((j * 37 + i * 91) % 900) + (i > 36 ? 700 : 0),
}))).filter(({ date }) => !date.startsWith('2026-03-29T02'))
const mesure = buildMeasure(releves, { grandeurMetier: 'CONS', unite: 'W', pas: 'PT30M' })

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(TS))
  useDatePreferencesStore.setState({ preset: 'rolling' })
  vi.mocked(apiClient.get).mockReset()
})

afterEach(() => {
  act(() => useDatePreferencesStore.setState({ preset: originalPreset }))
  vi.useRealTimers()
})

it.each([
  ['EDF', 'Zen Week-End', 'BASE_WEEKEND'], ['Engie', 'Happy Week-end', 'BASE_WEEKEND'],
  ['EDF', 'Zen Week-End Plus', 'HC_WEEKEND'], ['Enercoop', 'FlexiWatt Nuit & Week-end', 'HC_NUIT_WEEKEND'],
  ['OHM', 'Week-end', 'HC_NUIT_WEEKEND'], ['Alterna', 'Base week-end', 'BASE_WEEKEND'],
  ['Alterna', 'HC week-end', 'HC_WEEKEND'], ['Alterna', 'Nuit et week-end', 'HC_NUIT_WEEKEND'],
] as const)('%s, %s donne le même coût annuel que le simulateur', async (providerName, name, offer_type) => {
  const offre = {
    id: 'offre', provider_id: 'p', providerName, name, offer_type, subscription_price: '0',
    base_price: '0.20000', base_price_weekend: '0.10000', hc_price: '0.10000', hp_price: '0.30000',
    hc_price_weekend: '0.05000', hp_price_weekend: '0.05000',
  }
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  queryClient.setQueryData(['consumptionDetail', PDL_ID, 'lot'], { success: true, data: mesure, timestamp: TS })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  const { result } = renderHook(() => useConsumptionEuroCalcs({
    selectedPDL: PDL_ID, selectedPDLDetails: { offpeak_hours: compteur } as unknown as PDL, selectedOffer: offre as unknown as SelectedOfferWithProvider, hcHpCalculationTrigger: 0,
  }), { wrapper })
  await waitFor(() => expect(result.current.yearlyCosts).toHaveLength(1))
  const [periode] = result.current.yearlyCosts

  const simulateur = computeWeekendCost(consumptionPointsFromMeasures([mesure]), offre, {
    providerName, offpeakConfigAt: offpeakConfigResolver(compteur),
  })
  const creux = simulateur.hcKwh + simulateur.hcWeekendKwh
  expect(periode.days).toBe(365)
  expect(simulateur.energyCost).toBeGreaterThan(500)
  expect(periode.consumptionCost).toBeCloseTo(simulateur.energyCost, 6)
  expect(periode.totalKwh).toBeCloseTo(creux + simulateur.hpKwh + simulateur.baseWeekdayKwh + simulateur.baseWeekendKwh, 6)
  if (offer_type !== 'BASE_WEEKEND') expect(periode.hcKwh).toBeCloseTo(creux, 6)
  const chemins = vi.mocked(apiClient.get).mock.calls.map(([path]) => path)
  expect(chemins).not.toContain('tempo/days')
  expect(chemins).not.toContain('zen-flex/days')
})
