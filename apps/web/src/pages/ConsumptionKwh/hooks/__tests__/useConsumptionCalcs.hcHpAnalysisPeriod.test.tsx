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

// Heures creuses saisonnières (#218, MED-146) : un point à 03:00 par jour, HC en hiver (02:00-06:00),
// HP en été (11:00-15:00). Du 13/10/2025 au 12/10/2026 : 151 jours d'hiver (1/11 au 31/3), 214 d'été.
describe('Répartition HC/HP annuelle : heures creuses saisonnières', () => {
  const seasonal = {
    ranges: ['22:00-06:00'],
    seasons: { since: '2025-01-01', winter: ['02:00-06:00'], summer: ['11:00-15:00'] },
  }

  const periodFor = (selectedPDLDetails: Record<string, unknown>) => {
    useDatePreferencesStore.setState({ preset: 'custom', customDate: { day: 13, month: 10 } })
    const client = new QueryClient()
    client.setQueryData(['consumptionDetail', 'pdl'], { data: sparseCurve('2024-10-13', '2026-12-03') })
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
    const { result } = renderHook(() => useConsumptionCalcs({ consumptionData: null, maxPowerData: null, detailData: null, selectedPDL: 'pdl', selectedPDLDetails, hcHpCalculationTrigger: 0, detailDateRange: null }), { wrapper })
    return result.current.hcHpByYear.find(p => p.startDate.toISOString().slice(0, 10) === '2025-10-13')!
  }

  it('plages de la saison du jour', () => {
    const period = periodFor({ offpeak_hours: seasonal })
    expect(period.hcKwh).toBeCloseTo(151 * 0.5)
    expect(period.hpKwh).toBeCloseTo(214 * 0.5)
  })

  it('option Tempo : plages habituelles toute l année', () => {
    const period = periodFor({ offpeak_hours: seasonal, pricing_option: 'TEMPO' })
    expect(period.hcKwh).toBeCloseTo(182.5)
    expect(period.hpKwh).toBeCloseTo(0)
  })
})

describe('Répartition HC/HP annuelle : libellés des périodes (MED-184)', () => {
  const periods = () => {
    const client = new QueryClient()
    client.setQueryData(['consumptionDetail', 'pdl'], { data: sparseCurve('2024-10-13', '2026-12-03') })
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
    const { result } = renderHook(() => useConsumptionCalcs({ consumptionData: null, maxPowerData: null, detailData: null, selectedPDL: 'pdl', selectedPDLDetails: { offpeak_hours: { ranges: ['22:00-06:00'] } }, hcHpCalculationTrigger: 0, detailDateRange: null }), { wrapper })
    return result.current.hcHpByYear
  }

  it('date personnalisée : libellés et débuts des périodes à cheval sur deux années', () => {
    useDatePreferencesStore.setState({ preset: 'custom', customDate: { day: 13, month: 10 } })
    const result = periods()
    expect(result.map(p => p.startDate.toISOString().slice(0, 10))).toEqual(['2026-10-13', '2025-10-13', '2024-10-13'])
    expect(result.map(p => (p as any).periodLabel)).toEqual(['2026-2027', '2025-2026', '2024-2025'])
  })

  it('année calendaire : libellés des années civiles', () => {
    useDatePreferencesStore.setState({ preset: 'calendar' })
    expect(periods().map(p => (p as any).periodLabel)).toEqual(['2026', '2025', '2024'])
  })

  it('année glissante : libellés des années de fin', () => {
    useDatePreferencesStore.setState({ preset: 'rolling' })
    expect(periods().map(p => (p as any).periodLabel)).toEqual(['2026', '2025', '2024'])
  })
})
