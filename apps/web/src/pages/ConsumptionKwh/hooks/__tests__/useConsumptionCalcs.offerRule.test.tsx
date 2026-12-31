import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { offersWithHistoryQueryOptions, providersQueryOptions } from '@/api/energyQueries'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { buildMeasure } from '@/utils/enedisMeasure'
import type { OffpeakConfig } from '@/utils/offpeakHours'
import { useConsumptionCalcs } from '../useConsumptionCalcs'
import { useKwhOffpeak } from '../useKwhOffpeak'
import { useSelectedOffer } from '../useSelectedOffer'

// La requête des fournisseurs reste en attente jusqu'au remplissage du cache.
vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn(() => new Promise(() => {})) } }))

const original = useDatePreferencesStore.getState().preset
beforeEach(() => {
  useDatePreferencesStore.setState({ preset: 'calendar' })
})
afterEach(() => {
  cleanup()
  useDatePreferencesStore.setState({ preset: original })
})

const fournisseurs = [
  { id: 'p1', name: 'EDF' }, { id: 'p2', name: 'Enercoop' }, { id: 'p3', name: 'OHM' },
]
const offres = [
  { id: 'saisons', provider_id: 'p2', offer_type: 'SEASONAL', name: 'Flexi WATT - 2 saisons' },
  { id: 'nuit', provider_id: 'p2', offer_type: 'HC_NUIT_WEEKEND', name: 'FlexiWatt Nuit & Week-end' },
  { id: 'edf', provider_id: 'p1', offer_type: 'HC_WEEKEND', name: 'Zen Week-End Plus' },
  { id: 'ohm', provider_id: 'p3', offer_type: 'HC_NUIT_WEEKEND', name: 'Week-end' },
  { id: 'base', provider_id: 'p1', offer_type: 'BASE_WEEKEND', name: 'Zen Week-End' },
  { id: 'hc', provider_id: 'p1', offer_type: 'HC_HP', name: 'Heures creuses' },
].map(offre => ({ ...offre, subscription_price: 0 }))

const compteur = { ranges: ['22:00-06:00'] }
const mercredi = { ranges: [], full_offpeak_weekdays: [2] }
const saisons = { ...compteur, seasons: { winter: ['01:00-06:00'], summer: ['12:00-15:00'] } }

function releves(jour: string) {
  return Array.from({ length: 48 }, (_, i) => ({
    date: `${jour}T${String(i >> 1).padStart(2, '0')}:${i % 2 ? '30' : '00'}:00`, value: 1000,
  }))
}

function setup(id: string, jours: string[], offpeak_hours: OffpeakConfig | null = compteur, pricing_option = 'HC_HP', tardif = false) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  client.setQueryData(offersWithHistoryQueryOptions().queryKey, offres)
  if (!tardif) client.setQueryData(providersQueryOptions().queryKey, fournisseurs)
  const data = buildMeasure(jours.flatMap(releves), { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' })
  client.setQueryData(['consumptionDetail', 'pdl', 'lot'], { data })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  const details = { selected_offer_id: id, pricing_option, offpeak_hours }
  const { result } = renderHook(() => {
    const { selectedOffer } = useKwhOffpeak(details)
    const { hcHpByYear, monthlyHcHpByYear } = useConsumptionCalcs({
      selectedPDL: 'pdl', selectedPDLDetails: details, selectedOffer, hcHpCalculationTrigger: 0,
      consumptionData: null, maxPowerData: null, detailData: null, detailDateRange: null,
    })
    return { selectedOffer, hcHpByYear, monthlyHcHpByYear }
  }, { wrapper })
  return { result, client, wrapper }
}

function verifier(calcul: ReturnType<typeof setup>['result']['current'], mois: string, hcKwh: number, hpKwh: number) {
  expect.soft(calcul.hcHpByYear).toMatchObject([{ periodLabel: '2026', hcKwh, hpKwh }])
  expect.soft(calcul.monthlyHcHpByYear).toMatchObject([{ year: '2026', months: [{ monthKey: mois, hcKwh, hpKwh }] }])
}

it('retrouve le fournisseur par son identifiant et le transmet à la page kWh', () => {
  const { result, wrapper } = setup('ohm', ['2026-07-14'])
  const direct = renderHook(() => useSelectedOffer('ohm'), { wrapper })
  const attendu = { ...offres.find(o => o.id === 'ohm'), providerName: 'OHM' }
  expect.soft(direct.result.current).toMatchObject(attendu)
  expect.soft(result.current.selectedOffer).toMatchObject(attendu)
})

describe('Répartition annuelle et mensuelle', () => {
  it.each([
    ['saisons', '2026-01-15', 20, 28],
    ['saisons', '2026-07-16', 12, 36],
    ['saisons', '2026-04-06', 48, 0],
    ['saisons', '2026-07-18', 48, 0],
    ['nuit', '2026-07-16', 14, 34],
    ['nuit', '2026-07-14', 48, 0],
    ['nuit', '2026-07-18', 48, 0],
    ['edf', '2026-07-16', 16, 32],
    ['edf', '2026-07-14', 48, 0],
    ['ohm', '2026-07-14', 16, 32],
    ['ohm', '2026-07-18', 48, 0],
    ['base', '2026-07-18', 16, 32],
    ['hc', '2026-07-18', 16, 32],
  ] as const)('%s le %s donne %i HC et %i HP', (id, jour, hc, hp) => {
    verifier(setup(id, [jour]).result.current, jour.slice(0, 7), hc, hp)
  })

  it.each([
    ['edf', '2026-07-16', 16, 32],
    ['edf', '2026-07-18', 48, 0],
    ['nuit', '2026-07-16', 14, 34],
    ['saisons', '2026-07-16', 12, 36],
  ] as const)('%s sans plage le %s', (id, jour, hc, hp) => {
    verifier(setup(id, [jour], null).result.current, '2026-07', hc, hp)
  })

  it('garde le mensuel vide en HC_HP sans plage', () => {
    const { result } = setup('hc', ['2026-07-16'], null)
    expect(result.current.hcHpByYear).toMatchObject([{ hcKwh: 16, hpKwh: 32 }])
    expect(result.current.monthlyHcHpByYear).toEqual([])
  })

  it.each(['HC_HP', 'TEMPO'])('EDF respecte le mercredi seul coché malgré l’option %s', option => {
    verifier(setup('edf', ['2026-07-15'], mercredi, option).result.current, '2026-07', 48, 0)
    verifier(setup('edf', ['2026-07-16'], mercredi, option).result.current, '2026-07', 0, 48)
  })

  it('EDF suit les saisons du compteur en semaine', () => {
    const { result } = setup('edf', ['2026-01-15', '2026-07-16'], saisons)
    expect(result.current.hcHpByYear).toMatchObject([{ hcKwh: 16, hpKwh: 80 }])
    expect(result.current.monthlyHcHpByYear).toMatchObject([{ months: [
      { monthKey: '2026-01', hcKwh: 10, hpKwh: 38 },
      { monthKey: '2026-07', hcKwh: 6, hpKwh: 42 },
    ] }])
  })

  it('Enercoop Nuit & Week-end bascule à minuit', () => {
    // Vendredi et lundi, 0h-6h et 23h-24h donnent chacun 14 HC et 34 HP.
    // Samedi et dimanche entiers ajoutent 96 HC, soit 124 HC et 68 HP.
    const jours = ['2026-03-06', '2026-03-07', '2026-03-08', '2026-03-09']
    verifier(setup('nuit', jours).result.current, '2026-03', 124, 68)
  })

  it('recalcule le 14 juillet à l’arrivée du fournisseur Enercoop', async () => {
    const { result, client } = setup('nuit', ['2026-07-14'], compteur, 'HC_HP', true)
    expect(result.current.selectedOffer).toEqual({ ...offres.find(o => o.id === 'nuit'), providerName: undefined })
    verifier(result.current, '2026-07', 14, 34)
    act(() => { client.setQueryData(providersQueryOptions().queryKey, fournisseurs) })
    await waitFor(() => expect(result.current.selectedOffer).toMatchObject({ providerName: 'Enercoop' }))
    verifier(result.current, '2026-07', 48, 0)
  })
})
