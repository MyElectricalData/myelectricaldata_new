import { afterEach, describe, expect, it } from 'vitest'
import { renderHook } from '@testing-library/react'
import { useProductionCalcs } from '../useProductionCalcs'
import { dailyHistory } from '@/test/history'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'

const original = useDatePreferencesStore.getState()
afterEach(() => useDatePreferencesStore.setState({ preset: original.preset, customDate: original.customDate }))
const data = dailyHistory('PROD', 1000, '2024-10-13', '2026-12-03')
const renderCalcs = () => renderHook(() => useProductionCalcs({ productionData: data, detailData: null })).result.current.chartData

describe('Production : période d’analyse', () => {
  it('custom 13 octobre : bloc annuel complet et somme journalière', () => {
    useDatePreferencesStore.setState({ preset: 'custom', customDate: { day: 13, month: 10 } })
    const period = renderCalcs().byYear.find(p => p.year === '2025-2026')
    expect(period).toBeDefined()
    expect(period!.startDate.toISOString().slice(0, 10)).toBe('2025-10-13')
    expect(period!.endDate.toISOString().slice(0, 10)).toBe('2026-10-12')
    expect(period!.production).toBe(365000)
  })
  it('rolling : conserve la fenêtre glissante actuelle', () => {
    useDatePreferencesStore.setState({ preset: 'rolling' })
    const period = renderCalcs().byYear.find(p => p.year === '2026')!
    expect(period.endDate.toISOString().slice(0, 10)).toBe('2026-12-03')
    expect(period.production).toBe(365000)
  })
})
