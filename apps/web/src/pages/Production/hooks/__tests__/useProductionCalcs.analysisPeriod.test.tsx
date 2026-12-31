import { afterEach, describe, expect, it, vi } from 'vitest'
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

// MED-319 : à l'ouest de Greenwich, le mois affiché était celui d'avant
describe.each(['Europe/Paris', 'America/New_York', 'Pacific/Auckland'])('Production : libellés des mois depuis %s', zone => {
  afterEach(() => vi.unstubAllEnvs())

  it('le mois de chaque ligne, au total et par période', () => {
    vi.stubEnv('TZ', zone)
    useDatePreferencesStore.setState({ preset: 'calendar' })
    const { byMonth, yearsByPeriod } = renderCalcs()
    const label = (month: string, rows: { month: string; monthLabel: string }[]) => rows.find(m => m.month === month)?.monthLabel

    expect(byMonth[0]).toMatchObject({ month: '2024-10', monthLabel: 'oct. 2024' })
    expect(label('2026-01', byMonth)).toBe('janv. 2026')
    const period = yearsByPeriod!.find(p => p.label === '2026')!
    expect(period.byMonth[0]).toMatchObject({ month: '2026-01', monthLabel: 'janv. 2026' })
    expect(label('2026-12', period.byMonth)).toBe('déc. 2026')
  })
})
