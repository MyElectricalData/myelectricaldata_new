import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { usePdlStore } from '@/stores/pdlStore'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { buildMeasure } from '@/utils/enedisMeasure'
import Production from '../index'

const pdl = '99999999999991'
const pdls = [{ id: 'prod', usage_point_id: pdl, is_active: true, has_production: true, has_consumption: false }]
vi.mock('@/hooks/useAllPdls', () => ({ useAllPdls: () => ({ allPdls: pdls }) }))
vi.mock('@/hooks/useIsDemo', () => ({ useIsDemo: () => false }))
vi.mock('@/hooks/useUnifiedDataFetch', () => ({ useUnifiedDataFetch: () => ({ fetchAllData: vi.fn() }) }))
vi.mock('@/hooks/useResponsiveDayCount', () => ({ useResponsiveDayCount: () => 7 }))
vi.mock('@/api/enedis', () => ({ enedisApi: { getProductionDaily: vi.fn(), getProductionDetailBatch: vi.fn() } }))
vi.mock('@/api/sync', () => ({ syncApi: { getStatusPdl: vi.fn().mockResolvedValue(null) } }))
vi.mock('@/stores/notificationStore', () => ({ toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn() } }))
vi.mock('../components/YearlyProductionCards', () => ({ YearlyProductionCards: () => null }))
vi.mock('../components/YearlyProduction', () => ({ YearlyProduction: () => null }))
vi.mock('../components/AnnualProductionCurve', () => ({ AnnualProductionCurve: () => null }))
vi.mock('@/components/LoadingOverlay', () => ({ LoadingOverlay: ({ children }: { children: ReactNode }) => <div>{children}</div> }))
vi.mock('@/components/LoadingPlaceholder', () => ({ LoadingPlaceholder: () => null }))

type Point = { time: string; power: number; powerWeekAgo?: number; powerYearAgo?: number }
const chart = vi.hoisted(() => ({ data: [] as Point[] }))
vi.mock('recharts', () => {
  const Nothing = () => null
  return {
    ResponsiveContainer: ({ children }: { children: ReactNode }) => <div>{children}</div>,
    LineChart: ({ data }: { data: Point[] }) => {
      chart.data = data
      return null
    },
    Line: Nothing, XAxis: Nothing, YAxis: Nothing, CartesianGrid: Nothing,
    Tooltip: Nothing, Legend: Nothing, ReferenceArea: Nothing,
  }
})

const times = Array.from({ length: 48 }, (_, i) => `${String(Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}`)
const days = ['2025-12-29', ...Array.from({ length: 8 }, (_, i) => `2026-12-${22 + i}`)]
const base = (day: string) => day === '2025-12-29' ? 9 : Number(day.slice(-2)) - 21
const kw = (day: string, time: string) => base(day) + (time === '00:00' ? 6 : time === '14:00' ? 4 : 0)

const originalPdl = usePdlStore.getState().selectedPdl
const originalPreset = useDatePreferencesStore.getState().preset
let client: QueryClient

beforeEach(() => {
  usePdlStore.setState({ selectedPdl: pdl })
  useDatePreferencesStore.setState({ preset: 'rolling' })
  client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
})

afterEach(() => {
  cleanup()
  client.clear()
  chart.data = []
  usePdlStore.setState({ selectedPdl: originalPdl })
  useDatePreferencesStore.setState({ preset: originalPreset })
  vi.useRealTimers()
  vi.unstubAllEnvs()
  vi.clearAllMocks()
})

async function open(format: string) {
  const readings = days.flatMap(day => times.map(time => {
    const local = `${day}T${time}:00`
    const zoned = `${local}+01:00`
    const date = format === 'naïf' ? local : format === 'UTC' ? new Date(zoned).toISOString() : zoned
    return { date, value: kw(day, time) * 1000 }
  }))
  const daily = days.map(day => ({ date: `${day}T12:00:00`, value: (24 * base(day) + 5) * 1000 }))
  client.setQueryData(['productionDaily', pdl], {
    success: true, data: buildMeasure(daily, { grandeurMetier: 'PROD', unite: 'Wh' }),
  })
  client.setQueryData(['productionDetail', pdl], {
    success: true, data: buildMeasure(readings, { grandeurMetier: 'PROD', unite: 'W', pas: 'PT30M' }),
  })
  render(<QueryClientProvider client={client}><Production /></QueryClientProvider>)
  // Initialisation de la page puis fin du fondu.
  for (let i = 0; i < 6; i++) {
    await act(async () => { await vi.advanceTimersByTimeAsync(250) })
  }
}

describe.each(['Europe/Paris', 'America/New_York', 'Pacific/Auckland'])('Production depuis %s', zone => {
  it.each(['naïf', 'avec décalage', 'UTC'])('format %s, affiche le 29 décembre et superpose les pics à minuit et 14 h', async format => {
    vi.stubEnv('TZ', zone)
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-12-30T12:00:00Z'))
    await open(format)

    expect.soft(screen.getByRole('button', { name: /décembre 2026/ })).toHaveTextContent('29 décembre 2026')
    // 24 h à 8 kW et deux pics de 30 minutes ajoutant 3 et 2 kWh.
    const tab = screen.queryByRole('button', { name: /29 déc.*kWh/ })
    expect.soft(tab?.textContent ?? 'absent', 'Onglet du 29 décembre').toMatch(/197[.,]00\s*kWh/)
    expect.soft(chart.data.map(p => p.time)).toEqual(times)
    fireEvent.click(screen.getByRole('button', { name: 'Semaine -1' }))
    fireEvent.click(screen.getByRole('button', { name: 'Année -1' }))
    for (const [key, day] of [
      ['power', '2026-12-29'], ['powerWeekAgo', '2026-12-22'], ['powerYearAgo', '2025-12-29'],
    ] as const) {
      expect.soft(chart.data.map(p => p[key]), `Puissances du ${day}`).toEqual(times.map(time => kw(day, time)))
    }
  })
})
