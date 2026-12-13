import type { ReactNode } from 'react'
import { afterEach, describe, expect, it } from 'vitest'
import { renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { loadCurve } from '@/test/loadCurve'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { useConsumptionCalcs } from '../useConsumptionCalcs'

const original = useDatePreferencesStore.getState()
afterEach(() => useDatePreferencesStore.setState({ preset: original.preset, customDate: original.customDate }))
const readings = ['2026-01-15', '2026-01-17', '2026-01-18'].flatMap(day =>
  [['03:00', 1000], ['12:00', 2000], ['14:00', 3000], ['19:00', 4000], ['21:00', 5000], ['07:30', 6000], ['08:00', 7000], ['22:30', 8000], ['06:30', 9000]]
    .map(([time, value]) => ({ date: `${day} ${time}:00`, value: Number(value), interval_length: 'PT30M' })))
const zen = { offer_type: 'SEASONAL', name: 'Zen Week-End - Option Flex', hc_schedules: null }
function calculate(selectedPDLDetails: Record<string, unknown>, selectedOffer?: any) {
  useDatePreferencesStore.setState({ preset: 'calendar' })
  const client = new QueryClient()
  client.setQueryData(['consumptionDetail', 'pdl'], { data: loadCurve(readings) })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  return renderHook(() => useConsumptionCalcs({ consumptionData: null, maxPowerData: null, detailData: null, selectedPDL: 'pdl', selectedPDLDetails, selectedOffer, hcHpCalculationTrigger: 0, detailDateRange: null }), { wrapper }).result.current
}
function expectTotals(result: ReturnType<typeof calculate>, hc: number, hp: number) {
  expect(result.hcHpByYear[0].hcKwh).toBeCloseTo(hc)
  expect(result.hcHpByYear[0].hpKwh).toBeCloseTo(hp)
  const month = result.monthlyHcHpByYear[0].months.find(m => m.monthKey === '2026-01')!
  expect(month.hcKwh).toBeCloseTo(hc)
  expect(month.hpKwh).toBeCloseTo(hp)
}
describe('calculs Zen Flex en semaine et le week-end', () => {
  it('remplace la grille Enedis par la grille EDF', () => {
    expectTotals(calculate({ pricing_option: 'HC_HP', offpeak_hours: { ranges: ['22:00-06:00'] } }, zen), 48, 19.5)
  })
  it('ignore les saisons et les jours entièrement HC du PDL', () => {
    expectTotals(calculate({ pricing_option: 'HC_HP', offpeak_hours: { ranges: ['22:00-06:00'], full_offpeak_weekdays: [5, 6], seasons: { since: '2026-01-01', summer: ['10:00-12:00'], winter: ['01:00-02:00'] } } }, zen), 48, 19.5)
  })
  it('calcule aussi pour un PDL BASE sans plage', () => {
    expectTotals(calculate({ pricing_option: 'BASE', offpeak_hours: null }, zen), 48, 19.5)
  })
  it('utilise les horaires lisibles de l’offre', () => {
    expectTotals(calculate({ pricing_option: 'HC_HP', offpeak_hours: { ranges: ['22:00-06:00'] } }, { ...zen, hc_schedules: { monday: '23:00-07:00' } }), 15, 52.5)
  })
  it.each([undefined, { offer_type: 'BASE' }])('conserve la plage Enedis sans offre Zen Flex : %j', offer => {
    expectTotals(calculate({ pricing_option: 'HC_HP', offpeak_hours: { ranges: ['22:00-06:00'] } }, offer), 13.5, 54)
  })
  it('conserve le repli Tempo', () => {
    expectTotals(calculate({ pricing_option: 'TEMPO', offpeak_hours: null }, { offer_type: 'TEMPO' }), 13.5, 54)
  })
})
