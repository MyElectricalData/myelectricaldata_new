import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, render } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { usePdlStore } from '@/stores/pdlStore'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { buildMeasure } from '@/utils/enedisMeasure'
import ConsumptionKwh from '../index'

const { ejpDays } = vi.hoisted(() => ({
  ejpDays: [
    { date: '2026-03-04', is_peak: false, updated_at: null }, { date: '2026-03-05', is_peak: true, updated_at: null },
    { date: '2026-03-06', is_peak: false, updated_at: null }, { date: '2026-03-07', is_peak: false, updated_at: null },
  ],
}))

const pdl = {
  id: 'pdl-id', usage_point_id: '12345678901234', is_active: true, has_consumption: true,
  pricing_option: 'EJP', offpeak_hours: null, selected_offer_id: null,
}

vi.mock('@/hooks/useAllPdls', () => ({ useAllPdls: () => ({ allPdls: [pdl] }) }))
vi.mock('@/hooks/useIsDemo', () => ({ useIsDemo: () => false }))
vi.mock('@/hooks/useUnifiedDataFetch', () => ({ useUnifiedDataFetch: () => ({ fetchAllData: vi.fn() }) }))
vi.mock('@/api/enedis', () => ({ enedisApi: { getConsumptionDaily: vi.fn(), getMaxPower: vi.fn(), getConsumptionDetailBatch: vi.fn() } }))
vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn(async (path: string) => path === 'ejp/days'
  ? { success: true, data: ejpDays, timestamp: '' }
  : new Promise(() => {})) } }))
vi.mock('@/api/admin', () => ({ adminApi: { clearAllConsumptionCache: vi.fn() } }))
vi.mock('../components/YearlyConsumption', () => ({ YearlyConsumption: () => null }))
vi.mock('../components/AnnualCurve', () => ({ AnnualCurve: () => null }))
vi.mock('../components/PowerPeaks', () => ({ PowerPeaks: () => null }))
vi.mock('../components/YearlyStatCards', () => ({ YearlyStatCards: () => null }))
vi.mock('../components/InfoBlock', () => ({ InfoBlock: () => null }))
vi.mock('@/components/LoadingOverlay', () => ({ LoadingOverlay: () => null }))
vi.mock('@/components/LoadingPlaceholder', () => ({ LoadingPlaceholder: () => null }))

type Split = { hcKwh: number; hpKwh: number; unknownDays?: unknown }
const children = vi.hoisted(() => ({
  annual: vi.fn((_props: { hcHpByYear: Split[] }) => null),
  monthly: vi.fn((_props: { monthlyHcHpByYear: Array<{ months: Split[] }> }) => null),
  curve: vi.fn((_props: { ejpCalendar?: ReadonlyMap<string, boolean> | null; offpeakHours?: unknown }) => null),
}))
vi.mock('../components/HcHpDistribution', () => ({ HcHpDistribution: children.annual }))
vi.mock('../components/MonthlyHcHp', () => ({ MonthlyHcHp: children.monthly }))
vi.mock('@/components/DetailedCurve', () => ({ DetailedCurve: children.curve }))

describe('ConsumptionKwh, PDL en EJP sans plage du compteur (issue #299)', () => {
  const originalPdl = usePdlStore.getState().selectedPdl
  const originalPreset = useDatePreferencesStore.getState().preset

  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-03-09T12:00:00'))
    usePdlStore.setState({ selectedPdl: pdl.usage_point_id })
    useDatePreferencesStore.setState({ preset: 'calendar' })
  })
  afterEach(() => {
    cleanup()
    vi.useRealTimers()
    usePdlStore.setState({ selectedPdl: originalPdl })
    useDatePreferencesStore.setState({ preset: originalPreset })
  })

  it('monte les deux répartitions et transmet le calendrier à la courbe, sans heures creuses', async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
    const days = ['2026-03-05', '2026-03-07']
    const daily = days.map(day => ({ date: day + 'T12:00:00', value: 12000 }))
    const detail = days.flatMap(day => Array.from({ length: 48 }, (_, i) => ({
      date: `${day}T${String(Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}:00`, value: 500, interval_length: 'PT30M',
    })))
    const cache = (key: string, points: typeof daily, options: Parameters<typeof buildMeasure>[1]) =>
      client.setQueryData([key, pdl.usage_point_id], { success: true, data: buildMeasure(points, options) })
    cache('consumptionDaily', daily, { grandeurMetier: 'CONS', unite: 'Wh' })
    cache('maxPower', daily, { grandeurMetier: 'CONS', unite: 'VA' })
    cache('consumptionDetail', detail, { grandeurMetier: 'CONS', unite: 'W', pas: 'PT30M' })

    render(<QueryClientProvider client={client}><ConsumptionKwh /></QueryClientProvider>)
    for (let i = 0; i < 8; i++) {
      await act(async () => { await vi.advanceTimersByTimeAsync(250) })
    }

    // 500 W toute la journée : 12 kWh par jour. Le 5 : 7 h normales, 17 h de pointe ; le 7 : tout en normal
    const year = children.annual.mock.lastCall![0].hcHpByYear[0]
    expect(year.hcKwh).toBeCloseTo(15.5, 6)
    expect(year.hpKwh).toBeCloseTo(8.5, 6)
    expect(year.unknownDays).toBeUndefined()
    const months = children.monthly.mock.lastCall![0].monthlyHcHpByYear[0].months
    expect(months.reduce((sum, month) => sum + month.hpKwh, 0)).toBeCloseTo(8.5, 6)
    const curve = children.curve.mock.lastCall![0]
    expect(curve.ejpCalendar?.get('2026-03-05')).toBe(true)
    expect(curve.offpeakHours).toBeUndefined()
    client.clear()
  })
})
