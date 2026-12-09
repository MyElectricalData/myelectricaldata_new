import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, it, expect } from 'vitest'
import { renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { EnergyOffer } from '@/api/energy'
import type { APIResponse, EnedisMeasure } from '@/types/api'
import { buildMeasure } from '@/utils/enedisMeasure'
import { useConsumptionEuroCalcs } from '../useConsumptionEuroCalcs'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'

// PR #221 (MED-127) : le coût moyen mensuel se calcule sur les JOURS COUVERTS par les données.
// Une période glissante de 365 jours touche 13 mois du calendrier (deux mois partiels), mais ne
// représente que 12 mois de données : diviser par le nombre de mois du calendrier sous-estimait de 8 %.

const PDL = '12345678901234'
const MONTH_DAYS = 365.25 / 12
const KWH_PER_DAY = 10
const BASE_PRICE = 0.2 // €/kWh
const SUBSCRIPTION = 12 // €/mois

const OFFER: EnergyOffer = {
  id: 'base-test',
  provider_id: 'test',
  name: 'Base test',
  offer_type: 'BASE',
  subscription_price: SUBSCRIPTION,
  base_price: BASE_PRICE,
  power_kva: 6,
  is_active: true,
}

// Un relevé par jour à midi (heure locale, comme les points « d » de la passerelle), valeur en Wh :
// aucun pas ni heures creuses en jeu, seul le nombre de jours couverts compte
const dayReading = (isoDay: string) => ({ date: `${isoDay}T12:00:00`, value: KWH_PER_DAY * 1000 })

// Deux relevés par jour (6 h et 18 h, la moitié de la journée chacun) : le dernier relevé tombe en fin de journée
const halfDayReadings = (isoDay: string) => [
  { date: `${isoDay}T06:00:00`, value: (KWH_PER_DAY / 2) * 1000 },
  { date: `${isoDay}T18:00:00`, value: (KWH_PER_DAY / 2) * 1000 },
]

// Jours calendaires consécutifs depuis `from` (YYYY-MM-DD), calculés en UTC pour ne pas dépendre du fuseau du test
const days = (from: string, count: number): string[] => {
  const [year, month, day] = from.split('-').map(Number)
  return Array.from({ length: count }, (_, i) => new Date(Date.UTC(year, month - 1, day + i)).toISOString().slice(0, 10))
}

function renderCalcs(isoDays: string[][], toReadings: (isoDay: string) => ReturnType<typeof dayReading>[] = (d) => [dayReading(d)]) {
  const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  // Une requête de cache par lot de jours, sous la clé que lit le hook : ['consumptionDetail', pdl, ...]
  isoDays.forEach((batch, index) => {
    const measure: EnedisMeasure = buildMeasure(batch.flatMap(toReadings), { grandeurMetier: 'CONS', unite: 'Wh' })
    const response: APIResponse<EnedisMeasure> = { success: true, data: measure, timestamp: '2026-11-28T12:00:00Z' }
    queryClient.setQueryData(['consumptionDetail', PDL, `lot-${index}`], response)
  })
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  )
  return renderHook(
    () =>
      useConsumptionEuroCalcs({
        selectedPDL: PDL,
        selectedPDLDetails: undefined,
        selectedOffer: OFFER,
        hcHpCalculationTrigger: 0,
      }),
    { wrapper },
  ).result.current.yearlyCosts
}

describe('useConsumptionEuroCalcs : moyennes sur les jours couverts (MED-127)', () => {
  // Périodes de 365 jours = année glissante : depuis MED-38 elles suivent la période d'analyse (Tempo par défaut)
  const originalPreset = useDatePreferencesStore.getState().preset
  beforeEach(() => useDatePreferencesStore.setState({ preset: 'rolling' }))
  afterEach(() => useDatePreferencesStore.setState({ preset: originalPreset }))

  it("une période de 365 jours sur 13 mois du calendrier vaut 12 mois, pas 13", () => {
    // 14/11/2025 au 13/11/2026 : novembre 2025 et novembre 2026 sont deux mois partiels
    const [period] = renderCalcs([days('2025-11-14', 365)])

    expect(period.months).toHaveLength(13)
    expect(period.days).toBe(365)
    expect(period.totalKwh).toBeCloseTo(365 * KWH_PER_DAY, 6)
    expect(period.consumptionCost).toBeCloseTo(365 * KWH_PER_DAY * BASE_PRICE, 6)

    expect(period.avgDailyCost).toBeCloseTo(period.totalCost / 365, 6)
    expect(period.avgMonthlyCost).toBeCloseTo((period.totalCost / 365) * MONTH_DAYS, 6)
    expect(period.avgMonthlyKwh).toBeCloseTo(KWH_PER_DAY * MONTH_DAYS, 6)

    // Garde indépendante de la formule : une année de données vaut ~12 mois (365 / 30,4375 = 11,99)
    expect(period.avgMonthlyCost).toBeGreaterThan(period.totalCost / 12.1)
    expect(period.avgMonthlyCost).toBeLessThan(period.totalCost / 11.9)
  })

  it('des trous dans les données ne diluent pas la moyenne : on divise par les jours couverts', () => {
    // Deux mois pleins de relevés sur 10 jours chacun : 20 jours couverts, 2 mois du calendrier
    const [period] = renderCalcs([[...days('2026-03-01', 10), ...days('2026-10-01', 10)]])

    expect(period.months).toHaveLength(2)
    expect(period.days).toBe(20)
    expect(period.avgDailyCost).toBeCloseTo(period.totalCost / 20, 6)
    expect(period.avgMonthlyCost).toBeCloseTo((period.totalCost / 20) * MONTH_DAYS, 6)
    // 10 kWh/jour partout : la consommation moyenne d'un mois ne dépend pas des trous
    expect(period.avgMonthlyKwh).toBeCloseTo(KWH_PER_DAY * MONTH_DAYS, 6)
  })

  it('chaque période de 365 jours a ses propres jours couverts', () => {
    // 730 jours consécutifs, du 15/11/2024 au 13/11/2026 : deux périodes glissantes complètes
    const [recent, previous] = renderCalcs([days('2024-11-15', 730)])

    expect(recent.days).toBe(365)
    expect(previous.days).toBe(365)
    expect(recent.avgMonthlyKwh).toBeCloseTo(KWH_PER_DAY * MONTH_DAYS, 6)
    expect(previous.avgMonthlyKwh).toBeCloseTo(KWH_PER_DAY * MONTH_DAYS, 6)
    expect(previous.avgMonthlyCost).toBeCloseTo((previous.totalCost / 365) * MONTH_DAYS, 6)
  })

  it('les périodes couvrent des jours entiers : le premier jour garde ses relevés du matin', () => {
    // Dernier relevé le 13/11/2026 à 18 h : la période commence le 14/11/2025 à minuit, pas à 18 h.
    // Avant le correctif, le relevé de 6 h du 14/11/2025 sortait des deux périodes alors que ce jour
    // comptait comme couvert (abonnement et moyennes sur une journée entière, consommation sur une moitié)
    const [recent, previous] = renderCalcs([days('2024-11-15', 730)], halfDayReadings)

    expect(recent.days).toBe(365)
    expect(recent.totalKwh).toBeCloseTo(365 * KWH_PER_DAY, 6)
    expect(previous.days).toBe(365)
    expect(previous.totalKwh).toBeCloseTo(365 * KWH_PER_DAY, 6)
    expect(recent.avgMonthlyKwh).toBeCloseTo(KWH_PER_DAY * MONTH_DAYS, 6)
  })

  it('courbe au pas de 30 min horodatée en début d\'intervalle (00:00 à 23:30) : aucun relevé perdu entre les périodes', () => {
    // La passerelle recule chaque point de la courbe à DÉBUT d'intervalle (enedis_format.py) : le dernier relevé
    // d'une journée est à 23:30. Instants réels pas à pas (changements d'heure compris : 46 ou 50 relevés ces jours-là)
    const WH = 100
    const readings: { date: string; value: number }[] = []
    const pad = (n: number) => String(n).padStart(2, '0')
    for (let t = new Date(2024, 10, 15, 0, 0); t < new Date(2026, 10, 15, 0, 0); t = new Date(t.getTime() + 30 * 60 * 1000)) {
      readings.push({
        date: `${t.getFullYear()}-${pad(t.getMonth() + 1)}-${pad(t.getDate())}T${pad(t.getHours())}:${pad(t.getMinutes())}:00`,
        value: WH,
      })
    }
    const [recent, previous] = renderCalcs([readings.map((r) => r.date)], (date) => [{ date, value: WH }])

    expect(recent.days).toBe(365)
    expect(previous.days).toBe(365)
    // Avant le correctif, les relevés de 00:00 à 23:00 du premier jour de la période récente sortaient des deux
    // Attendu : les instants distincts. Au passage à l'heure d'hiver, « 02:00 » et « 02:30 » sans décalage existent
    // deux fois et le hook les dédoublonne par instant (comportement antérieur, hors MED-127)
    const instants = new Set(readings.map((r) => new Date(r.date).toISOString())).size
    expect(recent.totalKwh + previous.totalKwh).toBeCloseTo((instants * WH) / 1000, 6)
  })
})
