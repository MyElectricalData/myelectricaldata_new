import type { ReactNode } from 'react'
import { afterEach, describe, expect, it } from 'vitest'
import { renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { loadCurve } from '@/test/loadCurve'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { useConsumptionCalcs } from '../useConsumptionCalcs'

const original = useDatePreferencesStore.getState()
afterEach(() => useDatePreferencesStore.setState({ preset: original.preset, customDate: original.customDate }))

// MED-237 : le catalogue des offres arrive après les relevés. Les calculs mémoïsés doivent être refaits
// quand selectedOffer passe de undefined à une offre Zen Flex, sinon la page reste sur les plages Enedis.
const readings = [['03:00', 1000], ['14:00', 3000], ['19:00', 4000], ['22:30', 8000]]
  .map(([time, value]) => ({ date: `2026-01-15 ${time}:00`, value: Number(value), interval_length: 'PT30M' }))
const details = { pricing_option: 'HC_HP', offpeak_hours: { ranges: ['22:00-06:00'] } }
const zen = { offer_type: 'SEASONAL', name: 'Zen Week-End - Option Flex', hc_schedules: null }

describe('calculs HC/HP à l’arrivée de l’offre Zen Flex (MED-237)', () => {
  it('recalcule annuel et mensuel quand selectedOffer apparaît', () => {
    useDatePreferencesStore.setState({ preset: 'calendar' })
    const client = new QueryClient()
    client.setQueryData(['consumptionDetail', 'pdl'], { data: loadCurve(readings) })
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
    const { result, rerender } = renderHook(({ selectedOffer }: { selectedOffer?: any }) => useConsumptionCalcs({
      consumptionData: null, maxPowerData: null, detailData: null, selectedPDL: 'pdl', selectedPDLDetails: details,
      selectedOffer, hcHpCalculationTrigger: 0, detailDateRange: null,
    }), { wrapper, initialProps: {} as { selectedOffer?: any } })
    // Plage Enedis 22h-6h : HC = 03:00 (0,5) + 22:30 (4,0) = 4,5 kWh
    expect(result.current.hcHpByYear[0].hcKwh).toBeCloseTo(4.5)
    rerender({ selectedOffer: zen })
    // Grille EDF : HC = 03:00 (0,5) + 14:00 (1,5) + 22:30 (4,0) = 6,0 kWh
    expect(result.current.hcHpByYear[0].hcKwh).toBeCloseTo(6)
    const month = result.current.monthlyHcHpByYear[0].months.find(m => m.monthKey === '2026-01')!
    expect(month.hcKwh).toBeCloseTo(6)
  })
})
