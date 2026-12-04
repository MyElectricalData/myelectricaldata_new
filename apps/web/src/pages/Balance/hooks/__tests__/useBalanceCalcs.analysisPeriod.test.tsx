import { afterEach, describe, expect, it } from 'vitest'
import { renderHook } from '@testing-library/react'
import { dailyHistory } from '@/test/history'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { useBalanceCalcs } from '../useBalanceCalcs'

const original = useDatePreferencesStore.getState()
afterEach(() => useDatePreferencesStore.setState({ preset: original.preset, customDate: original.customDate }))
describe('Bilan : période d’analyse', () => {
  it('custom : totaux annuels et colonnes mensuelles suivent les blocs du 13 octobre', () => {
    useDatePreferencesStore.setState({ preset: 'custom', customDate: { day: 13, month: 10 } })
    const consumption = dailyHistory('CONS', 1000, '2024-10-13', '2026-12-03')
    const production = dailyHistory('PROD', 2000, '2024-10-13', '2026-12-03')
    const { result } = renderHook(() => useBalanceCalcs(consumption, production))
    const period = result.current!.byYear.find(p => p.year === '2025-2026')
    expect(period).toBeDefined()
    expect(period).toMatchObject({ consumption: 365000, production: 730000, selfConsumptionRate: 50 })
    expect(result.current!.byMonth.find(m => m.month === 10)?.['conso_2025-2026']).toBe(32000)
    expect(result.current!.byMonth.reduce((sum, m) => sum + Number(m['conso_2025-2026'] || 0), 0)).toBe(period!.consumption)
  })
})
