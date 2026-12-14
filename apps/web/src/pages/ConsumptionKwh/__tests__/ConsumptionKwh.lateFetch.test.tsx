import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, render, screen } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { APIResponse, EnedisMeasure, PDL } from '@/types/api'
import { buildMeasure } from '@/utils/enedisMeasure'
import { usePdlStore } from '@/stores/pdlStore'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import ConsumptionKwh from '../index'

// MED-239 : après la fin du sondage du cache, une récupération doit aussi afficher les répartitions HC/HP.
const PDL_KEY = '12345678901234'
const PDL_DETAILS = { id: 'pdl-id', usage_point_id: PDL_KEY, is_active: true, has_consumption: true,
  pricing_option: 'HC_HP', offpeak_hours: { ranges: ['22:00-06:00'] } } as unknown as PDL
vi.mock('@/hooks/useAllPdls', () => ({ useAllPdls: () => ({ allPdls: [PDL_DETAILS] }) }))
vi.mock('@/hooks/useIsDemo', () => ({ useIsDemo: () => false }))
vi.mock('@/hooks/useUnifiedDataFetch', () => ({ useUnifiedDataFetch: () => ({ fetchAllData: vi.fn() }) }))
vi.mock('@/api/enedis', () => ({ enedisApi: { getConsumptionDaily: vi.fn(), getMaxPower: vi.fn(), getConsumptionDetailBatch: vi.fn() } }))
vi.mock('@/api/admin', () => ({ adminApi: { clearAllConsumptionCache: vi.fn() } }))
vi.mock('@/stores/notificationStore', () => ({ toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), loading: vi.fn(), dismiss: vi.fn() } }))
vi.mock('../components/HcHpDistribution', () => ({ HcHpDistribution: ({ hcHpByYear }: { hcHpByYear: unknown[] }) => <div data-testid="annual-hchp">{hcHpByYear.length}</div> }))
// data-at-mount : ce que voit l'initialiseur de selectedYears du vrai composant, qui ne se refait pas ensuite.
// Monté vide puis rempli, il garderait la sélection par défaut (indice 0) au lieu de la période complète.
vi.mock('../components/MonthlyHcHp', async () => {
  const { useState } = await vi.importActual<typeof import('react')>('react')
  return { MonthlyHcHp: ({ monthlyHcHpByYear }: { monthlyHcHpByYear: unknown[] }) => {
    const [atMount] = useState(monthlyHcHpByYear.length)
    return <div data-testid="monthly-hchp" data-at-mount={atMount}>{monthlyHcHpByYear.length}</div>
  } }
})
vi.mock('../components/YearlyConsumption', () => ({ YearlyConsumption: () => <div data-testid="yearly-consumption" /> }))
vi.mock('../components/AnnualCurve', () => ({ AnnualCurve: () => <div /> }))
vi.mock('../components/PowerPeaks', () => ({ PowerPeaks: () => <div /> }))
vi.mock('../components/YearlyStatCards', () => ({ YearlyStatCards: () => <div /> }))
vi.mock('../components/InfoBlock', () => ({ InfoBlock: () => <div /> }))
vi.mock('@/components/DetailedCurve', () => ({ DetailedCurve: ({ detailByDayData }: { detailByDayData: unknown[] }) => <div data-testid="detailed-curve">{detailByDayData.length} jours</div> }))
vi.mock('@/components/LoadingOverlay', () => ({ LoadingOverlay: ({ children }: { children: ReactNode }) => <div>{children}</div> }))
vi.mock('@/components/LoadingPlaceholder', () => ({ LoadingPlaceholder: () => <div /> }))

const days = (from: string, count: number): string[] => {
  const [year, month, day] = from.split('-').map(Number)
  return Array.from({ length: count }, (_, i) => new Date(Date.UTC(year, month - 1, day + i)).toISOString().slice(0, 10))
}
const response = (data: EnedisMeasure): APIResponse<EnedisMeasure> => ({ success: true, data, timestamp: '2026-11-28T12:00:00Z' })
const daily = () => response(buildMeasure(days('2026-11-01', 30).map(day => ({ date: `${day}T12:00:00`, value: 10_000 })), { grandeurMetier: 'CONS', unite: 'Wh' }))
const power = () => response(buildMeasure(days('2026-11-01', 30).map(day => ({ date: `${day}T12:00:00`, value: 3000 })), { grandeurMetier: 'CONS', unite: 'VA' }))
// Trois jours complets : le graphique détaillé exige au moins 40 points par jour.
const detail = () => response(buildMeasure(days('2026-11-20', 3).flatMap(day =>
  Array.from({ length: 48 }, (_, i) => ({ date: `${day}T${String(Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}:00`, value: 500, interval_length: 'PT30M' })),
), { grandeurMetier: 'CONS', unite: 'W' }))
const advance = async (ms: number) => {
  for (let elapsed = 0; elapsed < ms; elapsed += 250) {
    await act(async () => { await vi.advanceTimersByTimeAsync(250) })
  }
}
const writeCache = async (client: QueryClient) => {
  await act(async () => {
    client.setQueryData(['consumptionDaily', PDL_KEY], daily())
    client.setQueryData(['maxPower', PDL_KEY], power())
    client.setQueryData(['consumptionDetail', PDL_KEY], detail())
  })
}
const open = (client: QueryClient) => render(<QueryClientProvider client={client}><ConsumptionKwh /></QueryClientProvider>)
const expectDistribution = () => {
  expect(Number(screen.getByTestId('annual-hchp').textContent)).toBeGreaterThan(0)
  expect(Number(screen.getByTestId('monthly-hchp').textContent)).toBeGreaterThan(0)
  expect(Number(screen.getByTestId('monthly-hchp').dataset.atMount)).toBeGreaterThan(0)
}
describe('ConsumptionKwh : récupération tardive (MED-239)', () => {
  const originalPdl = usePdlStore.getState().selectedPdl
  const originalPreset = useDatePreferencesStore.getState().preset
  let client: QueryClient
  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-11-28T12:00:00'))
    usePdlStore.setState({ selectedPdl: PDL_KEY })
    useDatePreferencesStore.setState({ preset: 'calendar' })
    client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  })
  afterEach(() => {
    vi.useRealTimers()
    usePdlStore.setState({ selectedPdl: originalPdl })
    useDatePreferencesStore.setState({ preset: originalPreset })
    client.clear()
  })
  it('témoin : relevés en cache avant ouverture', async () => {
    await writeCache(client)
    open(client)
    await advance(2000)
    expectDistribution()
  })
  it('témoin : récupération pendant le sondage', async () => {
    open(client)
    await advance(2000)
    await writeCache(client)
    await advance(3000)
    expectDistribution()
  })
  it('affiche les répartitions après une récupération à 12 secondes', async () => {
    open(client)
    await advance(12_000)
    await writeCache(client)
    await advance(3000)
    expect(screen.getByTestId('yearly-consumption')).toBeInTheDocument()
    expect(screen.getByTestId('detailed-curve')).toHaveTextContent('3 jours')
    expectDistribution()
  })
})
