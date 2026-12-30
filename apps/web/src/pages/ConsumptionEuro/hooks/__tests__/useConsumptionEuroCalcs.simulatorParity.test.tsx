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
import { computeSeasonalCost } from '@/utils/simulatorSeasonal'
import type { SelectedOfferWithProvider } from '../../types/euro.types'
import { useConsumptionEuroCalcs } from '../useConsumptionEuroCalcs'

vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn() } }))

// MED-304 : sur la même année et la même courbe, la page Euro et le simulateur donnent le même coût de l'énergie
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

const calendrier = jours('2025-11-01', '2026-12-30')
// 6 jours rouges avant la période, 13 pendant la même saison (4 hors quota), 2 la saison suivante
const rouges = new Set([
  ...jours('2025-12-15', '2025-12-20'), ...jours('2026-01-05', '2026-01-10'), ...jours('2026-02-02', '2026-02-08'),
  '2026-12-07', '2026-12-08',
])
const couleur = (jour: string) => (calendrier.includes(jour) ? (rouges.has(jour) ? 'RED' : 'BLUE') : undefined)

// Courbe d'un an, irrégulière dans la journée et dans l'année, sans l'heure répétée du 25 octobre ni celle de
// 2 h le 29 mars, qui n'existe pas à Paris
const releves = jours('2025-12-30', '2026-12-29').flatMap((jour, j) => Array.from({ length: 48 }, (_, i) => ({
  date: `${jour}T${String(i >> 1).padStart(2, '0')}:${i % 2 ? '30' : '00'}:00`,
  value: 200 + ((j * 37 + i * 91) % 900) + (i > 36 ? 700 : 0),
}))).filter(({ date }) => !date.startsWith('2026-03-29T02'))
const mesure = buildMeasure(releves, { grandeurMetier: 'CONS', unite: 'W', pas: 'PT30M' })

// Prix en chaînes, comme l'API les rend
const prix = { hc_price_winter: '0.22356', hp_price_winter: '0.31601', hc_price_summer: '0.13831', hp_price_summer: '0.19567' }

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date(TS))
  useDatePreferencesStore.setState({ preset: 'rolling' })
  vi.mocked(apiClient.get).mockResolvedValue({
    success: true, timestamp: TS, data: calendrier.map(date => ({ date, color: couleur(date) })),
  })
})

afterEach(() => {
  act(() => useDatePreferencesStore.setState({ preset: originalPreset }))
  vi.useRealTimers()
})

it.each([
  ['Octopus', 'Eco Fixe Base', { hc_price_winter: '0.25', hp_price_winter: '0.25', hc_price_summer: '0.15', hp_price_summer: '0.15' }],
  ['Octopus', 'Eco Fixe HPHC', {}],
  ['LLUM energie', 'Offre HEURES PLEINES / HEURES CREUSES (MU4)', {}],
  ['Enercoop', 'FlexiWatt 2 saisons', {}],
  ['Enercoop', 'FlexiWatt 2 saisons + Pointe Mobile', { peak_day_price: '0.53744' }],
  ['Alterna', 'Saisonnière à jours de pointe', { peak_day_price: '0.53744' }],
])('%s, %s : même coût de l’énergie que le simulateur', async (providerName, name, surcharge) => {
  const offre = {
    id: 'offre', provider_id: 'p', providerName, name, offer_type: 'SEASONAL', subscription_price: '15', ...prix, ...surcharge,
  } as unknown as SelectedOfferWithProvider
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  queryClient.setQueryData(['consumptionDetail', PDL_ID, 'lot'], { success: true, data: mesure, timestamp: TS })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  const { result } = renderHook(() => useConsumptionEuroCalcs({
    selectedPDL: PDL_ID, selectedPDLDetails: { offpeak_hours: compteur } as unknown as PDL, selectedOffer: offre, hcHpCalculationTrigger: 0,
  }), { wrapper })
  await waitFor(() => expect(result.current.yearlyCosts).toHaveLength(1))
  const [periode] = result.current.yearlyCosts

  const simulateur = computeSeasonalCost(consumptionPointsFromMeasures([mesure]), offre, {
    providerName, offpeakConfigAt: offpeakConfigResolver(compteur), colorOf: couleur, calendarDays: calendrier,
  })
  expect(periode.days).toBe(365)
  expect(simulateur.energyCost).toBeGreaterThan(500)
  expect(periode.consumptionCost).toBeCloseTo(simulateur.energyCost, 6)
  expect(periode.hcKwh + periode.hpKwh).toBeCloseTo(
    simulateur.hcWinterKwh + simulateur.hpWinterKwh + simulateur.hcSummerKwh + simulateur.hpSummerKwh + simulateur.peakDayKwh, 6)
  if (name.includes('Pointe Mobile')) expect(simulateur.enercoopPeakDays).toBe(11)
})
