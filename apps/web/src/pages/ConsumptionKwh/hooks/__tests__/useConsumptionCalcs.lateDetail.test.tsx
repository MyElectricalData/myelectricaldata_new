import type { ReactNode } from 'react'
import { afterEach, describe, expect, it } from 'vitest'
import { act, renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { EnedisMeasure } from '@/types/api'
import { loadCurve } from '@/test/loadCurve'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { useConsumptionCalcs } from '../useConsumptionCalcs'

// MED-239 : l'arrivée tardive de la courbe doit relancer les calculs sans déclencheur supplémentaire.
const original = useDatePreferencesStore.getState()
afterEach(() => useDatePreferencesStore.setState({ preset: original.preset, customDate: original.customDate }))
const details = { pricing_option: 'HC_HP', offpeak_hours: { ranges: ['22:00-06:00'] } }
const curve = loadCurve([
  { date: '2026-01-15 03:00:00', value: 1000, interval_length: 'PT30M' },
  { date: '2026-01-15 14:00:00', value: 3000, interval_length: 'PT30M' },
  { date: '2026-01-15 22:30:00', value: 8000, interval_length: 'PT30M' },
])

describe('calculs HC/HP à l’arrivée tardive de la courbe (MED-239)', () => {
  it('recalcule les répartitions annuelle et mensuelle à l’arrivée du détail', () => {
    useDatePreferencesStore.setState({ preset: 'calendar' })
    const client = new QueryClient()
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
    const { result, rerender } = renderHook(({ detailData }: { detailData: EnedisMeasure | null }) => useConsumptionCalcs({
      consumptionData: null, maxPowerData: null, detailData, selectedPDL: 'pdl', selectedPDLDetails: details,
      selectedOffer: undefined, hcHpCalculationTrigger: 0, detailDateRange: null,
    }), { wrapper, initialProps: { detailData: null } as { detailData: EnedisMeasure | null } })
    expect(result.current.hcHpByYear).toEqual([])
    act(() => {
      client.setQueryData(['consumptionDetail', 'pdl'], { success: true, data: curve })
      rerender({ detailData: curve })
    })
    // HC : 0,5 + 4 kWh ; HP : 1,5 kWh, chaque point durant 30 minutes.
    expect(result.current.hcHpByYear[0]?.hcKwh).toBeCloseTo(4.5)
    expect(result.current.hcHpByYear[0]?.hpKwh).toBeCloseTo(1.5)
    const month = result.current.monthlyHcHpByYear[0]?.months.find(m => m.monthKey === '2026-01')
    expect(month?.hcKwh).toBeCloseTo(4.5)
  })
})
