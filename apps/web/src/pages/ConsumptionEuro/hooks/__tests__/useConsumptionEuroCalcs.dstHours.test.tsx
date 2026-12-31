import type { ReactNode } from 'react'
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it } from 'vitest'
import { cleanup, renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { EnergyOffer } from '@/api/energy'
import type { EnedisMeasure, MeasureReading, PDL } from '@/types/api'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { buildMeasure } from '@/utils/enedisMeasure'
import { consumptionPointsFromMeasures } from '@/utils/simulatorReadings'
import { useConsumptionEuroCalcs } from '../useConsumptionEuroCalcs'

const base: EnergyOffer = {
  id: 'base', provider_id: 'p', name: 'Base', offer_type: 'BASE', subscription_price: 0, base_price: 0.2,
}
const pdl = { offpeak_hours: { ranges: ['22:00-06:00'] } } as unknown as PDL
const measure = (readings: MeasureReading[]) =>
  buildMeasure(readings, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' })

function renderCalcs(lots: EnedisMeasure[], selectedOffer = base) {
  const client = new QueryClient()
  lots.forEach((data, i) => client.setQueryData(['consumptionDetail', 'pdl', `lot-${i}`], { data }))
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  return renderHook(() => useConsumptionEuroCalcs({
    selectedPDL: 'pdl', selectedPDLDetails: pdl, selectedOffer, hcHpCalculationTrigger: 0,
  }), { wrapper }).result.current.yearlyCosts[0]
}

// Horloge du compteur, indépendante du fuseau du navigateur. Un kWh par demi-heure.
function dayReadings(day: string) {
  const hours = Array.from({ length: 24 }, (_, i) => i)
  if (day === '2026-10-25') hours.splice(2, 0, 2)
  if (day === '2026-03-29') hours.splice(2, 1)
  return hours.flatMap(hour => ['00', '30'].map(minute => ({
    date: `${day}T${String(hour).padStart(2, '0')}:${minute}:00`, value: 1000,
  })))
}

const repeated = '2026-10-25T02:00:00'
const lot = (date: string, ...values: number[]) => measure(values.map(value => ({ date, value })))

declare const process: { env: { TZ?: string } }
const original = useDatePreferencesStore.getState()
beforeEach(() => useDatePreferencesStore.setState({ preset: 'calendar' }))
afterEach(() => {
  cleanup()
  useDatePreferencesStore.setState({ preset: original.preset })
})

describe.each(['Europe/Paris', 'America/New_York'])('Consommation en euros depuis %s', tz => {
  let originalTZ: string | undefined
  beforeAll(() => {
    originalTZ = process.env.TZ
    process.env.TZ = tz
  })
  afterAll(() => {
    if (originalTZ === undefined) delete process.env.TZ
    else process.env.TZ = originalTZ
  })

  it.each([
    ['2026-10-25', 53],
    ['2026-03-08', 48],
    ['2026-03-29', 46],
    ['2026-11-01', 48],
  ] as const)('%s : même énergie que le simulateur et coût au tarif Base', (day, kwh) => {
    const readings = dayReadings(day)
    if (day === '2026-10-25') {
      // Au second passage, 2 et 3 kWh au lieu de 1 et 1.
      readings[6].value = 2000
      readings[7].value = 3000
    }
    const data = measure(readings)
    const simulated = consumptionPointsFromMeasures([data]).reduce((sum, point) => sum + point.value, 0) / 1000
    const period = renderCalcs([data])
    expect.soft(period.totalKwh).toBe(kwh)
    expect.soft(period.totalKwh).toBe(simulated)
    expect.soft(period.consumptionCost).toBeCloseTo(kwh * 0.2, 6)
  })

  it('le 25 octobre, les deux passages à 2 h sont en heures creuses', () => {
    const period = renderCalcs([measure(dayReadings('2026-10-25'))], {
      ...base, offer_type: 'HC_HP', hc_price: 0.1, hp_price: 0.2,
    })
    expect(period).toMatchObject({ hcKwh: 18, hpKwh: 32, totalKwh: 50 })
    expect(period.consumptionCost).toBeCloseTo(8.2, 6)
  })

  it.each([
    { cas: '1+1', first: [1000], second: [4000], kwh: 1 },
    { cas: '1+2', first: [1000], second: [4000, 8000], kwh: 12 },
    { cas: '2+1', first: [1000, 2000], second: [4000], kwh: 3 },
    { cas: '2+2', first: [1000, 2000], second: [4000, 8000], kwh: 3 },
  ])('$cas à 2 h : le lot le plus complet gagne, le premier à égalité', ({ first, second, kwh }) => {
    expect(renderCalcs([lot(repeated, ...first), lot(repeated, ...second)]).totalKwh).toBe(kwh)
  })

  const midnight = '2026-01-15T00:00:00'
  const space = '2026-01-15 00:00:00'
  it('espace et T dans deux lots : un seul relevé', () => {
    expect(renderCalcs([lot(space, 1000), lot(midnight, 2000)]).totalKwh).toBe(1)
  })

  it('espace et T dans un même lot : un seul relevé', () => {
    const data = measure([{ date: space, value: 1000 }, { date: midnight, value: 2000 }])
    expect(renderCalcs([data]).totalKwh).toBe(1)
  })

  it('espace et T à 2 h : uniquement les deux relevés du premier lot', () => {
    const first = lot('2026-10-25 02:00:00', 1000, 2000)
    expect(renderCalcs([first, lot(repeated, 4000, 8000)]).totalKwh).toBe(3)
  })

  it('avec et sans secondes : un seul relevé', () => {
    expect(renderCalcs([lot('2026-01-15T00:00', 1000), lot(midnight, 2000)]).totalKwh).toBe(1)
  })

  it('2 h en été et 2 h en hiver avec décalages explicites : deux instants', () => {
    const data = measure([
      { date: '2026-10-25T02:00:00+02:00', value: 1000 },
      { date: '2026-10-25T02:00:00+01:00', value: 2000 },
    ])
    expect(renderCalcs([data]).totalKwh).toBe(3)
  })

  it('même instant avec deux décalages dans deux lots : un seul relevé', () => {
    const first = lot('2026-10-25T02:00:00+02:00', 1000)
    const second = lot('2026-10-25T01:00:00+01:00', 2000)
    expect(renderCalcs([first, second]).totalKwh).toBe(1)
  })
})
