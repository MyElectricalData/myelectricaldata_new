import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { offersWithHistoryQueryOptions, providersQueryOptions } from '@/api/energyQueries'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import type { MeasureReading, PDL } from '@/types/api'
import { buildMeasure } from '@/utils/enedisMeasure'
import { useEuroOffers } from '@/pages/ConsumptionEuro/hooks/useEuroOffers'
import { useConsumptionEuroCalcs } from '@/pages/ConsumptionEuro/hooks/useConsumptionEuroCalcs'
import { useKwhOffpeak } from '../useKwhOffpeak'
import { useConsumptionCalcs } from '../useConsumptionCalcs'

vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn() } }))

const original = useDatePreferencesStore.getState().preset
afterEach(() => {
  cleanup()
  useDatePreferencesStore.setState({ preset: original })
})

function courbe() {
  const releves: MeasureReading[] = []
  const debut = Date.parse('2025-11-01')
  const fin = Date.parse('2026-12-19')
  for (let t = debut, j = 0; t <= fin; t += 86400000, j++) {
    const jour = new Date(t).toISOString().slice(0, 10)
    const heures = Array.from({ length: 24 }, (_, i) => i)
    if (jour === '2026-03-29') heures.splice(2, 1)
    if (jour === '2026-10-25') heures.splice(2, 0, 2)
    heures.forEach((heure, i) => {
      for (const minute of [0, 30]) {
        const date = `${jour}T${String(heure).padStart(2, '0')}:${minute ? '30' : '00'}:00`
        // L'indice varie aussi entre les deux occurrences de 2 h en octobre.
        const value = 200 + ((j * 37 + i * 91 + minute * 7) % 900) + (heure >= 18 ? 700 : 0)
        releves.push({ date, value })
      }
    })
  }
  return releves
}

const releves = courbe()
const mesure = buildMeasure(releves, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' })

// Bornes incluses. Décembre 2025 est partagé entre les deux années glissantes.
function bilan(debut: string, fin: string) {
  const mois = new Map<string, number>()
  let total = 0
  for (const { date, value } of releves) {
    const jour = date.slice(0, 10)
    if (jour < debut || jour > fin) continue
    const cle = jour.slice(0, 7)
    mois.set(cle, (mois.get(cle) ?? 0) + value)
    total += value
  }
  return { total, mois }
}

const bilans = {
  rolling: new Map([
    ['2026', bilan('2025-12-20', '2026-12-19')], ['2025', bilan('2024-12-20', '2025-12-19')],
  ]),
  calendar: new Map([
    ['2026', bilan('2026-01-01', '2026-12-19')], ['2025', bilan('2025-01-01', '2025-12-31')],
  ]),
}

const plages = {
  ranges: ['22:00-06:00'],
  seasons: { since: '2026-01-01', winter: ['23:00-05:00'], summer: ['02:00-06:00', '12:00-16:00'] },
}
const compteurs = [
  { libelle: 'saisons', config: plages },
  { libelle: 'sans plage', config: null },
  { libelle: 'mercredi seul', config: { ranges: [], full_offpeak_weekdays: [2] } },
]
const offres = [
  { fournisseur: 'Enercoop', name: 'Flexi WATT - 2 saisons', offer_type: 'SEASONAL' },
  { fournisseur: 'Enercoop', name: 'FlexiWatt Nuit & Week-end', offer_type: 'HC_NUIT_WEEKEND' },
  { fournisseur: 'EDF', name: 'Zen Week-End Plus', offer_type: 'HC_WEEKEND' },
  { fournisseur: 'OHM', name: 'Week-end', offer_type: 'HC_NUIT_WEEKEND' },
]
const cas = [
  ...offres.flatMap(offre => compteurs.map(compteur => ({ ...offre, ...compteur }))),
  { fournisseur: 'EDF', name: 'Heures creuses', offer_type: 'HC_HP', ...compteurs[0] },
  { fournisseur: 'EDF', name: 'Zen Week-End', offer_type: 'BASE_WEEKEND', ...compteurs[0] },
]

function comparerPages({ fournisseur, name, offer_type, config }: typeof cas[number]) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  client.setQueryData(providersQueryOptions().queryKey, [{ id: 'p', name: fournisseur }])
  client.setQueryData(offersWithHistoryQueryOptions().queryKey, [{
    id: 'offre', provider_id: 'p', name, offer_type, subscription_price: 0,
    base_price: 0.2, base_price_weekend: 0.1, hc_price: 0.1, hp_price: 0.3, hc_price_weekend: 0.05,
    hc_price_winter: 0.15, hp_price_winter: 0.35, hc_price_summer: 0.1, hp_price_summer: 0.25,
  }])
  client.setQueryData(['consumptionDetail', 'pdl', 'lot'], { success: true, data: mesure })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  const details = { selected_offer_id: 'offre', pricing_option: 'HC_HP', offpeak_hours: config }
  const { result } = renderHook(() => {
    const { selectedOffer } = useKwhOffpeak(details)
    const kwh = useConsumptionCalcs({
      selectedPDL: 'pdl', selectedPDLDetails: details, selectedOffer, hcHpCalculationTrigger: 0,
      consumptionData: null, maxPowerData: null, detailData: null, detailDateRange: null,
    })
    const { selectedOfferWithProvider } = useEuroOffers({ selectedOfferId: details.selected_offer_id, comparisonOfferId: null })
    const { yearlyCosts } = useConsumptionEuroCalcs({
      selectedPDL: 'pdl', selectedPDLDetails: details as unknown as PDL, selectedOffer: selectedOfferWithProvider, hcHpCalculationTrigger: 0,
    })
    return { ...kwh, yearlyCosts }
  }, { wrapper })
  return result.current
}

type Repartition = { hcKwh: number; hpKwh: number }

function verifierTotal(valeurs: Repartition, wh: number | undefined, cle: string) {
  expect(wh, cle).toBeDefined()
  expect(valeurs.hcKwh + valeurs.hpKwh, cle).toBeCloseTo(wh! / 1000, 6)
}

function verifierParite(kwh: Repartition, euro: Repartition, cle: string) {
  expect(kwh.hcKwh, `HC de ${cle}`).toBeCloseTo(euro.hcKwh, 6)
  expect(kwh.hpKwh, `HP de ${cle}`).toBeCloseTo(euro.hpKwh, 6)
}

describe.each(['rolling', 'calendar'] as const)('Parité kWh et Euro en mode %s', preset => {
  it.each(cas)('$fournisseur, $name, compteur $libelle', scenario => {
    useDatePreferencesStore.setState({ preset })
    const { hcHpByYear, monthlyHcHpByYear, yearlyCosts } = comparerPages(scenario)
    const attendus = bilans[preset]

    // Vérifier les sommes avant la répartition, y compris les mois partiels de la page Euro.
    for (const periode of yearlyCosts) {
      const attendu = attendus.get(periode.year)
      verifierTotal(periode, attendu?.total, periode.year)
      for (const m of periode.months) verifierTotal(m, attendu?.mois.get(m.month), m.month)
    }
    for (const an of hcHpByYear) verifierTotal(an, attendus.get(an.periodLabel)?.total, an.periodLabel)
    for (const an of monthlyHcHpByYear) {
      for (const m of an.months) verifierTotal(m, attendus.get(an.year)?.mois.get(m.monthKey), m.monthKey)
    }

    // Aucune période ni aucun mois ne doit manquer d'un côté : la comparaison ne le verrait pas
    const moisDe = (annee: string) => [...attendus.get(annee)!.mois.keys()].sort()
    expect.soft(yearlyCosts.map(p => p.year)).toEqual(['2026', '2025'])
    expect.soft(hcHpByYear.map(an => an.periodLabel)).toEqual(['2026', '2025'])
    for (const p of yearlyCosts) expect.soft(p.months.map(m => m.month).sort(), `mois Euro de ${p.year}`).toEqual(moisDe(p.year))
    // Page kWh : seule la fenêtre 2026 a ses douze mois, celle de 2025 est écartée du mensuel
    expect.soft(monthlyHcHpByYear.map(an => an.year)).toEqual(['2026'])
    expect(monthlyHcHpByYear[0].months.map(m => m.monthKey)).toEqual(moisDe('2026'))

    const periodes = hcHpByYear.map(an => ({ an, euro: yearlyCosts.find(p => p.year === an.periodLabel)! }))
    const mois = monthlyHcHpByYear.flatMap(an => an.months.map(m => ({
      m, euro: yearlyCosts.find(p => p.year === an.year)!.months.find(e => e.month === m.monthKey)!,
    })))
    for (const { an, euro } of periodes) verifierParite(an, euro, an.periodLabel)
    for (const { m, euro } of mois) verifierParite(m, euro, m.monthKey)
  })
})
