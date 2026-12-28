import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { EnergyOffer } from '@/api/energy'
import { apiClient } from '@/api/client'
import type { MeasureReading, PDL } from '@/types/api'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { buildMeasure } from '@/utils/enedisMeasure'
import { useConsumptionEuroCalcs } from '../useConsumptionEuroCalcs'

vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn() } }))

// Les décimaux et les bornes nulles sont transmis tels quels par l'API.
const closed = {
  id: 'ancienne', provider_id: 'edf', name: 'Tarif Bleu', offer_type: 'BASE', power_kva: 6,
  base_price: '0.19520', subscription_price: '15.47', is_active: false,
  valid_from: null, valid_to: '2026-07-31T21:59:59Z',
} as unknown as EnergyOffer
const current: EnergyOffer = {
  ...closed, id: 'courante', base_price: 0.2001, subscription_price: 15.86, is_active: true,
  valid_from: '2026-07-31T22:00:00Z', valid_to: undefined,
}
const reading = (date: string, value = 10000) => ({ date, value })

function calculate(readings: MeasureReading[], selectedOffer: EnergyOffer, regulatedGrids?: EnergyOffer[]) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  client.setQueryData(['consumptionDetail', 'pdl'], {
    success: true, data: buildMeasure(readings, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' }),
  })
  const props = {
    selectedPDL: 'pdl', selectedOffer, hcHpCalculationTrigger: 0,
    selectedPDLDetails: { offpeak_hours: { ranges: ['22:00-06:00'] } } as unknown as PDL,
    ...(regulatedGrids && { regulatedGrids }),
  }
  return renderHook(() => useConsumptionEuroCalcs(props), {
    wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  }).result
}

const originalPreset = useDatePreferencesStore.getState().preset
beforeEach(() => {
  useDatePreferencesStore.setState({ preset: 'rolling' })
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-24T12:00:00Z'))
  vi.stubEnv('TZ', 'UTC')
})
afterEach(() => {
  useDatePreferencesStore.setState({ preset: originalPreset })
  vi.unstubAllEnvs()
  vi.useRealTimers()
})

describe('Calcul des coûts avec les grilles successives', () => {
  it('facture les mois complets de juillet et août selon leurs tarifs respectifs', () => {
    const readings = ['07', '08'].flatMap(month => Array.from({ length: 31 }, (_, i) =>
      reading(`2026-${month}-${String(i + 1).padStart(2, '0')}T12:00:00Z`)))
    const [year] = calculate(readings, closed, [closed, current]).current.yearlyCosts
    // Juillet : 310 × 0,1952 + 15,47 = 75,982. Août : 310 × 0,2001 + 15,86 = 77,891.
    expect(year.months.map(m => m.month)).toEqual(['2026-07', '2026-08'])
    for (const [i, energy, subscription, total] of [[0, 60.512, 15.47, 75.982], [1, 62.031, 15.86, 77.891]]) {
      expect(year.months[i].consumptionCost).toBeCloseTo(energy, 8)
      expect(year.months[i].subscriptionCost).toBeCloseTo(subscription, 8)
      expect(year.months[i].totalCost).toBeCloseTo(total, 8)
    }
    expect(year).toMatchObject({ unknownGridDays: 0 })
    expect(year).not.toHaveProperty('unknownGridFirstDay')
    expect(year).not.toHaveProperty('unknownGridLastDay')
  })

  it('proratise chaque abonnement sur les jours distincts mesurés du mois', () => {
    const old = { ...closed, valid_to: '2026-07-15T21:59:59Z', subscription_price: 31 }
    const next = { ...current, valid_from: '2026-07-15T22:00:00Z', subscription_price: 62 }
    const [year] = calculate([
      reading('2026-07-15T10:00:00Z'), reading('2026-07-15T11:00:00Z'),
      reading('2026-07-16T10:00:00Z'), reading('2026-07-20T10:00:00Z'),
    ], old, [old, next]).current.yearlyCosts
    // Un jour à 31/31 € et deux jours à 62/31 € donnent 5 €.
    expect(year.months[0].subscriptionCost).toBeCloseTo(5, 8)
  })

  it('change les deux prix HC/HP dès minuit à Paris, même en navigateur UTC', () => {
    const old = { ...closed, offer_type: 'HC_HP', hc_price: 0.1, hp_price: 0.2 }
    const next = { ...current, offer_type: 'HC_HP', hc_price: 0.3, hp_price: 0.4 }
    const [year] = calculate([
      reading('2026-07-31T01:00:00Z'), reading('2026-07-31T10:00:00Z'),
      reading('2026-07-31T22:30:00Z'), reading('2026-08-01T10:00:00Z'),
    ], old, [old, next]).current.yearlyCosts
    // En juillet : 10 × 0,1 et 10 × 0,2. En août : 10 × 0,3 et 10 × 0,4.
    expect(year.months).toMatchObject([{ hcCost: 1, hpCost: 2 }, { hcCost: 3, hpCost: 4 }])
  })

  it('à 3 h le 1er août, applique la couleur du 31 juillet et le prix du 1er août', async () => {
    vi.mocked(apiClient.get).mockResolvedValue({
      success: true, timestamp: '2026-12-24T12:00:00Z', data: [{ date: '2026-07-31', color: 'RED' }, { date: '2026-08-01', color: 'BLUE' }],
    })
    const tempo = {
      offer_type: 'TEMPO', tempo_blue_hc: 0.1, tempo_blue_hp: 0.2, tempo_white_hc: 0.3,
      tempo_white_hp: 0.4, tempo_red_hc: 0.5, tempo_red_hp: 0.6,
    }
    const old = { ...closed, ...tempo }
    const next = { ...current, ...tempo, name: 'Tempo', tempo_red_hc: 0.7 }
    const result = calculate([reading('2026-08-01T03:00:00+02:00')], old, [old, next])
    await waitFor(() => expect(result.current.yearlyCosts).toHaveLength(1))
    // Dix kWh rouges en heures creuses au nouveau prix : 10 × 0,7 = 7 €.
    expect(result.current.yearlyCosts[0].hcCost).toBeCloseTo(7, 8)
  })

  it('chiffre les trous avec l’offre choisie et compte les jours distincts avec relevés', () => {
    const fallback = { ...closed, valid_to: '2026-07-10T21:59:59Z', base_price: 0.5, subscription_price: 31 }
    const next = { ...current, valid_from: '2026-07-20', base_price: 0.1, subscription_price: 62 }
    const [year] = calculate([
      reading('2026-07-18T10:00:00Z'), reading('2026-07-12T10:00:00Z'),
      reading('2026-07-12T11:00:00Z'), reading('2026-07-21T11:00:00Z'),
    ], fallback, [fallback, next]).current.yearlyCosts
    // Énergie : 30 × 0,5 + 10 × 0,1 = 16 €. Abonnement : (2 × 31 + 62)/31 = 4 €.
    expect(year).toMatchObject({
      consumptionCost: 16, subscriptionCost: expect.closeTo(4, 8), totalCost: expect.closeTo(20, 8),
      unknownGridDays: 2, unknownGridFirstDay: '2026-07-12', unknownGridLastDay: '2026-07-18',
    })
  })

  it('attribue les jours sans grille à leur propre période', () => {
    const [recent, previous] = calculate([
      reading('2025-07-12T10:00:00Z'), reading('2025-07-14T10:00:00Z'),
      reading('2026-07-11T10:00:00Z'), reading('2026-08-01T10:00:00Z'),
    ], current, [current]).current.yearlyCosts
    expect(recent).toMatchObject({
      unknownGridDays: 1, unknownGridFirstDay: '2026-07-11', unknownGridLastDay: '2026-07-11',
    })
    expect(previous).toMatchObject({
      unknownGridDays: 2, unknownGridFirstDay: '2025-07-12', unknownGridLastDay: '2025-07-14',
    })
  })

  it('conserve exactement le calcul historique sans chaîne ou avec une chaîne vide', () => {
    const selected = { ...closed, base_price: 0.2, subscription_price: 31 }
    const readings = [reading('2026-08-01T12:00:00Z')]
    // 10 × 0,2 = 2 € en HP, plus 31/31 = 1 € pour un seul jour.
    const amounts = { totalKwh: 10, hpKwh: 10, hcKwh: 0, hcCost: 0, hpCost: 2, consumptionCost: 2, subscriptionCost: 1, totalCost: 3 }
    const expected = [{
      ...amounts, year: '2026', periodLabel: '2 août 2025 - 1 août 2026', days: 1,
      avgDailyCost: 3, avgMonthlyCost: 3 * 30.4375, avgMonthlyKwh: 10 * 30.4375,
      months: [{ ...amounts, month: '2026-08', monthLabel: 'août 2026', daysWithData: 1 }],
    }]
    for (const grids of [undefined, []]) {
      expect(calculate(readings, selected, grids).current.yearlyCosts).toStrictEqual(expected)
    }
  })
})
