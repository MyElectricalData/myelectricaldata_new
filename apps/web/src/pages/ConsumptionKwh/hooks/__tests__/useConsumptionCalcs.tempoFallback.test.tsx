import type { ReactNode } from 'react'
import { afterEach, describe, expect, it } from 'vitest'
import { renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { loadCurve } from '@/test/loadCurve'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { useConsumptionCalcs } from '../useConsumptionCalcs'

const original = useDatePreferencesStore.getState()
afterEach(() => useDatePreferencesStore.setState({ preset: original.preset, customDate: original.customDate }))

// MED-236 (#274) : les points à 22:30 et 06:30 distinguent le repli de la plage saisie.
const readings = [
  ['03:00', 1000], ['12:00', 1000], ['22:30', 2000], ['06:30', 4000],
].map(([time, value]) => ({ date: `2026-01-15 ${time}:00`, value: Number(value), interval_length: 'PT30M' }))

function calculate(selectedPDLDetails: Record<string, unknown>) {
  useDatePreferencesStore.setState({ preset: 'calendar' })
  const client = new QueryClient()
  client.setQueryData(['consumptionDetail', 'pdl'], { data: loadCurve(readings) })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  return renderHook(() => useConsumptionCalcs({ consumptionData: null, maxPowerData: null, detailData: null, selectedPDL: 'pdl', selectedPDLDetails, hcHpCalculationTrigger: 0, detailDateRange: null }), { wrapper }).result.current
}

describe('calcul HC/HP avec repli Tempo (MED-236)', () => {
  it('répartit les relevés mensuels et annuels selon 22 h-6 h sans plage', () => {
    const result = calculate({ pricing_option: 'TEMPO', offpeak_hours: null })
    expect(result.hcHpByYear[0].hcKwh).toBeCloseTo(1.5)
    expect(result.hcHpByYear[0].hpKwh).toBeCloseTo(2.5)
    expect(result.monthlyHcHpByYear).not.toHaveLength(0)
    const month = result.monthlyHcHpByYear[0].months.find(m => m.monthKey === '2026-01')!
    expect(month.hcKwh).toBeCloseTo(1.5)
    expect(month.hpKwh).toBeCloseTo(2.5)
  })

  it('donne priorité à la plage saisie 23 h-7 h', () => {
    const result = calculate({ pricing_option: 'TEMPO', offpeak_hours: { ranges: ['23:00-07:00'] } })
    const month = result.monthlyHcHpByYear[0].months.find(m => m.monthKey === '2026-01')!
    expect(month.hcKwh).toBeCloseTo(2.5)
    expect(month.hpKwh).toBeCloseTo(1.5)
    expect(result.hcHpByYear[0].hcKwh).toBeCloseTo(2.5)
    expect(result.hcHpByYear[0].hpKwh).toBeCloseTo(1.5)
  })

  it('ne produit pas de répartition mensuelle en HC_HP sans plage', () => {
    expect(calculate({ pricing_option: 'HC_HP', offpeak_hours: null }).monthlyHcHpByYear).toEqual([])
  })
})
