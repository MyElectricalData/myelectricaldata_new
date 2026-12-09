import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { daysBetween } from '@/test/history'
import { buildMeasure } from '@/utils/enedisMeasure'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { useConsumptionEuroCalcs } from '../useConsumptionEuroCalcs'
import type { EnergyOffer } from '@/api/energy'

const original = useDatePreferencesStore.getState()
const offer: EnergyOffer = { id: 'test', provider_id: 'test', name: 'Base', offer_type: 'BASE', subscription_price: 0, base_price: 0.2, power_kva: 6, is_active: true }
function calculate() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const readings = daysBetween('2024-10-13', '2026-12-03').map(date => ({ date: `${date}T12:00:00`, value: 1000 }))
  client.setQueryData(['consumptionDetail', 'pdl'], { success: true, data: buildMeasure(readings, { grandeurMetier: 'CONS', unite: 'Wh' }) })
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  return renderHook(() => useConsumptionEuroCalcs({ selectedPDL: 'pdl', selectedPDLDetails: undefined, selectedOffer: offer, hcHpCalculationTrigger: 0 }), { wrapper }).result.current.yearlyCosts
}
beforeEach(() => { vi.useFakeTimers(); vi.setSystemTime(new Date('2026-12-04T12:00:00Z')) })
afterEach(() => { vi.useRealTimers(); useDatePreferencesStore.setState({ preset: original.preset, customDate: original.customDate }) })
describe('Consommation euros : période d’analyse', () => {
  it('custom : périodes courante et précédente délimitées au 13 octobre', () => {
    useDatePreferencesStore.setState({ preset: 'custom', customDate: { day: 13, month: 10 } })
    const [current, previous] = calculate()
    expect([current.year, previous.year]).toEqual(['2026-2027', '2025-2026'])
    expect([current.days, previous.days]).toEqual([52, 365])
    expect([current.totalKwh, previous.totalKwh]).toEqual([52, 365])
  })
  it('rolling : deux périodes de 365 jours', () => {
    useDatePreferencesStore.setState({ preset: 'rolling' })
    const periods = calculate()
    expect(periods.map(p => p.days)).toEqual([365, 365])
    expect(periods.map(p => p.totalKwh)).toEqual([365, 365])
  })
})
