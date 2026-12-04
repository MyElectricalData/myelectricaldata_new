import type { ReactNode } from 'react'
import { afterEach, describe, expect, it } from 'vitest'
import { renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { sparseCurve } from '@/test/history'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { useConsumptionCalcs } from '../useConsumptionCalcs'

const original = useDatePreferencesStore.getState()
afterEach(() => useDatePreferencesStore.setState({ preset: original.preset, customDate: original.customDate }))
describe('Répartition HC/HP annuelle', () => {
  it('custom : les relevés sont regroupés du 13 octobre au 12 octobre', () => {
    useDatePreferencesStore.setState({ preset: 'custom', customDate: { day: 13, month: 10 } })
    const client = new QueryClient()
    client.setQueryData(['consumptionDetail', 'pdl'], { data: sparseCurve('2024-10-13', '2026-12-03') })
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
    const { result } = renderHook(() => useConsumptionCalcs({ consumptionData: null, maxPowerData: null, detailData: null, selectedPDL: 'pdl', selectedPDLDetails: { offpeak_hours: { ranges: ['22:00-06:00'] } }, hcHpCalculationTrigger: 0, detailDateRange: null }), { wrapper })
    const period = result.current.hcHpByYear.find(p => p.startDate.toISOString().slice(0, 10) === '2025-10-13')
    expect(period).toBeDefined()
    expect(period!.endDate.toISOString().slice(0, 10)).toBe('2026-10-12')
    expect(period!.hcKwh).toBeCloseTo(182.5)
    expect(period!.hpKwh).toBeCloseTo(0)
  })
})
