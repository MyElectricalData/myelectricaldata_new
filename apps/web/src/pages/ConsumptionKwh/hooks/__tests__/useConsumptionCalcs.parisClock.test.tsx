import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it } from 'vitest'
import { cleanup, renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { MeasureReading } from '@/types/api'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { buildMeasure } from '@/utils/enedisMeasure'
import { useConsumptionCalcs } from '../useConsumptionCalcs'

declare const process: { env: { TZ?: string } }
const original = useDatePreferencesStore.getState().preset
let originalTZ: string | undefined
beforeEach(() => {
  originalTZ = process.env.TZ
  process.env.TZ = 'America/New_York'
  useDatePreferencesStore.setState({ preset: 'calendar' })
})
afterEach(() => {
  cleanup()
  if (originalTZ === undefined) delete process.env.TZ
  else process.env.TZ = originalTZ
  useDatePreferencesStore.setState({ preset: original })
})

const enercoop = { name: 'Flexi WATT - 2 saisons', offer_type: 'SEASONAL', providerName: 'Enercoop' }

function calculs(releves: MeasureReading[], plage = '22:00-06:00', selectedOffer?: typeof enercoop, jours?: MeasureReading[]) {
  const client = new QueryClient()
  const detailData = buildMeasure(releves, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M' })
  const consumptionData = jours ? buildMeasure(jours, { grandeurMetier: 'CONS', unite: 'Wh', pas: 'P1D' }) : null
  client.setQueryData(['consumptionDetail', 'pdl', 'lot'], { data: detailData })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  const { result } = renderHook(() => useConsumptionCalcs({
    consumptionData, maxPowerData: null, detailData, selectedPDL: 'pdl', selectedOffer,
    selectedPDLDetails: { offpeak_hours: { ranges: [plage] } },
    hcHpCalculationTrigger: 0, detailDateRange: null,
  }), { wrapper })
  return result.current
}

function journee(jour: string) {
  const heures = Array.from({ length: 24 }, (_, i) => i)
  if (jour === '2026-03-29') heures.splice(2, 1)
  if (jour === '2026-10-25') heures.splice(2, 0, 2)
  return heures.flatMap(h => ['00', '30'].map(m => ({
    date: `${jour}T${String(h).padStart(2, '0')}:${m}:00`, value: 1000,
  })))
}

describe.each(['Europe/Paris', 'America/New_York'])('Navigateur en %s', zone => {
  beforeEach(() => { process.env.TZ = zone })

  it('conserve les cinq heures creuses du 8 mars à Paris', () => {
    const { hcHpByYear, monthlyHcHpByYear } = calculs(journee('2026-03-08'), '22:00-03:00')
    const attendu = { hcKwh: 10, hpKwh: 38 }
    expect.soft(hcHpByYear).toMatchObject([attendu])
    expect.soft(monthlyHcHpByYear).toMatchObject([{ months: [attendu] }])
  })

  it.each([
    ['2026-03-29', 46], ['2026-10-25', 50],
  ] as const)('Enercoop 2 saisons classe tout le dimanche %s en HC', (jour, hcKwh) => {
    const { hcHpByYear, monthlyHcHpByYear } = calculs(journee(jour), '22:00-06:00', enercoop)
    expect.soft(hcHpByYear).toMatchObject([{ hcKwh, hpKwh: 0 }])
    expect.soft(monthlyHcHpByYear).toMatchObject([{ months: [{ monthKey: jour.slice(0, 7), hcKwh, hpKwh: 0 }] }])
  })
})

it('depuis New York, affiche les 48 horaires distincts du 8 mars', () => {
  const releves = journee('2026-03-08')
  const { detailByDayData } = calculs(releves)
  expect(detailByDayData).toMatchObject([{ date: '2026-03-08' }])
  expect(detailByDayData[0].data.map(point => point.time)).toEqual(releves.map(r => r.date.slice(11, 16)))
})

it.each([
  ['sans fuseau', (r: MeasureReading) => r.date],
  // 25/10/2026 : le jour de Paris commence à 22h UTC la veille, les 50 demi-heures se suivent en UTC
  ['en UTC', (_: MeasureReading, i: number) => new Date(Date.UTC(2026, 9, 24, 22, i * 30)).toISOString()],
] as const)('garde l’ordre des deux passages à 2 h le 25 octobre, relevés %s', (_, dateOf) => {
  const heures = journee('2026-10-25')
  const { detailByDayData } = calculs(heures.map((r, i) => ({ date: dateOf(r, i), value: 1000 + i })))
  const points = detailByDayData[0].data
  expect.soft(points.map(p => p.rawValue)).toEqual(heures.map((_, i) => 1000 + i))
  expect.soft(points.map(p => p.time)).toEqual(heures.map(r => r.date.slice(11, 16)))
})

it.each(['America/New_York', 'Europe/Paris', 'Asia/Tokyo'])('depuis %s, rattache les créneaux à avril et aux HC de Paris', zone => {
  process.env.TZ = zone
  // De 00h30 à 05h30 le 1er avril à Paris, onze débuts de créneau.
  const releves = [
    { date: '2026-03-31T22:30:00Z', value: 1000 },
    { date: '2026-03-31T19:00:00-04:00', value: 1000 },
    ...journee('2026-04-01').slice(3, 12).map(r => ({ ...r, date: r.date + '+02:00' })),
  ]
  const { hcHpByYear, monthlyHcHpByYear, detailByDayData } = calculs(releves)
  expect.soft(hcHpByYear).toMatchObject([{ hcKwh: 11, hpKwh: 0 }])
  expect.soft(monthlyHcHpByYear).toMatchObject([{ months: [{ monthKey: '2026-04', hcKwh: 11, hpKwh: 0 }] }])
  expect.soft(detailByDayData).toMatchObject([{ date: '2026-04-01', totalEnergyKwh: 11 }])
  expect.soft(detailByDayData[0]?.data[0]?.time).toBe('00:30')
})

it('depuis New York, nomme mars dans les quatre séries mensuelles', () => {
  const jours = [{ date: '2026-02-15', value: 1000 }, { date: '2026-03-15', value: 1000 }]
  const { chartData, monthlyHcHpByYear } = calculs(journee('2026-03-15'), '22:00-06:00', undefined, jours)
  const mars = { month: '2026-03', monthLabel: expect.stringMatching(/mars/i) }
  expect.soft(chartData.byMonth).toContainEqual(expect.objectContaining(mars))
  expect.soft(chartData.yearsByPeriod?.[0].byMonth).toContainEqual(expect.objectContaining(mars))
  expect.soft(chartData.yearsByPreset?.[0].byMonth).toContainEqual(expect.objectContaining(mars))
  expect.soft(monthlyHcHpByYear[0].months).toMatchObject([{ monthKey: '2026-03', month: expect.stringMatching(/mars/i) }])
})

it('classe le 31 décembre à 23h30 UTC dans l’année 2026 à Paris', () => {
  const { hcHpByYear, monthlyHcHpByYear } = calculs([{ date: '2025-12-31T23:30:00Z', value: 1000 }])
  expect.soft(hcHpByYear).toMatchObject([{ periodLabel: '2026', totalKwh: 1 }])
  expect.soft(monthlyHcHpByYear).toMatchObject([{ year: '2026', months: [{ monthKey: '2026-01', totalKwh: 1 }] }])
})

it('compte un seul jour de Paris à cheval sur deux dates UTC et deux jours de New York', () => {
  const { monthlyHcHpByYear } = calculs([
    { date: '2026-03-31T22:30:00Z', value: 1000 },
    { date: '2026-04-01T01:00:00Z', value: 1000 },
    { date: '2026-04-01T08:00:00Z', value: 1000 },
  ])
  expect(monthlyHcHpByYear[0].dataAvailable).toBe(1)
})
