import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, render } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { offersWithHistoryQueryOptions, providersQueryOptions } from '@/api/energyQueries'
import { usePdlStore } from '@/stores/pdlStore'
import { useDatePreferencesStore } from '@/stores/datePreferencesStore'
import { buildMeasure } from '@/utils/enedisMeasure'
import type { OffpeakRange } from '@/utils/offpeakHours'
import ConsumptionKwh from '../index'

const pdl = {
  id: 'pdl-id', usage_point_id: '12345678901234', is_active: true, has_consumption: true,
  pricing_option: 'HC_HP', offpeak_hours: null, selected_offer_id: 'selected',
}

vi.mock('@/hooks/useAllPdls', () => ({ useAllPdls: () => ({ allPdls: [pdl] }) }))
vi.mock('@/hooks/useIsDemo', () => ({ useIsDemo: () => false }))
vi.mock('@/hooks/useUnifiedDataFetch', () => ({ useUnifiedDataFetch: () => ({ fetchAllData: vi.fn() }) }))
vi.mock('@/api/enedis', () => ({ enedisApi: { getConsumptionDaily: vi.fn(), getMaxPower: vi.fn(), getConsumptionDetailBatch: vi.fn() } }))
vi.mock('@/api/client', () => ({ apiClient: { get: vi.fn(() => new Promise(() => {})) } }))
vi.mock('@/api/admin', () => ({ adminApi: { clearAllConsumptionCache: vi.fn() } }))
vi.mock('../components/YearlyConsumption', () => ({ YearlyConsumption: () => null }))
vi.mock('../components/AnnualCurve', () => ({ AnnualCurve: () => null }))
vi.mock('../components/PowerPeaks', () => ({ PowerPeaks: () => null }))
vi.mock('../components/YearlyStatCards', () => ({ YearlyStatCards: () => null }))
vi.mock('../components/InfoBlock', () => ({ InfoBlock: () => null }))
vi.mock('@/components/LoadingOverlay', () => ({ LoadingOverlay: () => null }))
vi.mock('@/components/LoadingPlaceholder', () => ({ LoadingPlaceholder: () => null }))

type OfferProps = { selectedOffer?: { name: string; offer_type: string; providerName?: string } }
type CurveProps = { detailByDayData: unknown[]; offerOffpeakRangesAt?: (day: string) => OffpeakRange[] | null }

const children = vi.hoisted(() => ({
  annual: vi.fn((_props: OfferProps & { hcHpByYear: unknown[] }) => null),
  monthly: vi.fn((_props: OfferProps & { monthlyHcHpByYear: unknown[] }) => null),
  curve: vi.fn((_props: CurveProps) => null),
}))
vi.mock('../components/HcHpDistribution', () => ({ HcHpDistribution: children.annual }))
vi.mock('../components/MonthlyHcHp', () => ({ MonthlyHcHp: children.monthly }))
vi.mock('@/components/DetailedCurve', () => ({ DetailedCurve: children.curve }))

const weekend = { name: 'FlexiWatt Nuit & Week-end', offer_type: 'HC_NUIT_WEEKEND' }
const classic = { name: 'Heures creuses', offer_type: 'HC_HP' }
const thursday = '2026-03-05'
const saturday = '2026-03-07'

function loadCatalog(client: QueryClient, offer: typeof weekend) {
  client.setQueryData(providersQueryOptions().queryKey, [
    { id: 'p1', name: 'EDF' },
    { id: 'p2', name: 'Enercoop' },
  ])
  client.setQueryData(offersWithHistoryQueryOptions().queryKey, [
    { id: 'other', provider_id: 'p1', subscription_price: 10, ...classic },
    { id: pdl.selected_offer_id, provider_id: 'p2', subscription_price: 10, ...offer },
  ])
}

async function open(client: QueryClient, offer?: typeof weekend) {
  if (offer) loadCatalog(client, offer)

  const days = [thursday, saturday]
  const daily = days.map(day => ({ date: day + 'T12:00:00', value: 12000 }))
  const detail = days.flatMap(day => Array.from({ length: 48 }, (_, i) => ({
    date: `${day}T${String(Math.floor(i / 2)).padStart(2, '0')}:${i % 2 ? '30' : '00'}:00`,
    value: 500, interval_length: 'PT30M',
  })))
  client.setQueryData(['consumptionDaily', pdl.usage_point_id], {
    success: true, data: buildMeasure(daily, { grandeurMetier: 'CONS', unite: 'Wh' }),
  })
  client.setQueryData(['maxPower', pdl.usage_point_id], {
    success: true, data: buildMeasure(daily, { grandeurMetier: 'CONS', unite: 'VA' }),
  })
  client.setQueryData(['consumptionDetail', pdl.usage_point_id], {
    success: true, data: buildMeasure(detail, { grandeurMetier: 'CONS', unite: 'W', pas: 'PT30M' }),
  })

  render(<QueryClientProvider client={client}><ConsumptionKwh /></QueryClientProvider>)
  for (let i = 0; i < 8; i++) {
    await act(async () => { await vi.advanceTimersByTimeAsync(250) })
  }
  const curve = children.curve.mock.lastCall![0]
  expect(curve.detailByDayData.length).toBeGreaterThan(0)
  return curve
}

describe('ConsumptionKwh, offre et relevés en cache', () => {
  const originalPdl = usePdlStore.getState().selectedPdl
  const originalPreset = useDatePreferencesStore.getState().preset
  let client: QueryClient

  beforeEach(() => {
    vi.useFakeTimers()
    vi.setSystemTime(new Date('2026-03-09T12:00:00'))
    usePdlStore.setState({ selectedPdl: pdl.usage_point_id })
    useDatePreferencesStore.setState({ preset: 'calendar' })
    client = new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: Infinity } } })
  })
  afterEach(() => {
    cleanup()
    vi.useRealTimers()
    vi.clearAllMocks()
    usePdlStore.setState({ selectedPdl: originalPdl })
    useDatePreferencesStore.setState({ preset: originalPreset })
    client.clear()
  })

  it('transmet les répartitions et le fournisseur aux deux blocs', async () => {
    await open(client, weekend)
    const annual = children.annual.mock.lastCall![0]
    const monthly = children.monthly.mock.lastCall![0]
    const expected = { ...weekend, providerName: 'Enercoop' }
    expect.soft(annual.hcHpByYear.length).toBeGreaterThan(0)
    expect.soft(monthly.monthlyHcHpByYear.length).toBeGreaterThan(0)
    expect.soft(annual.selectedOffer).toMatchObject(expected)
    expect(monthly.selectedOffer).toMatchObject(expected)
  })

  it('ne monte le bloc mensuel qu’avec des données, pour présélectionner la bonne année si l’offre arrive tard', async () => {
    await open(client)
    expect(children.monthly).not.toHaveBeenCalled()
    await act(async () => {
      loadCatalog(client, weekend)
      await vi.advanceTimersByTimeAsync(250)
    })
    expect(children.monthly.mock.calls[0][0].monthlyHcHpByYear.length).toBeGreaterThan(0)
  })

  it('transmet à la courbe le samedi entier et la nuit du jeudi', async () => {
    const { offerOffpeakRangesAt } = await open(client, weekend)
    expect(offerOffpeakRangesAt).toBeTypeOf('function')
    expect(offerOffpeakRangesAt!(saturday)).toEqual([{ startHour: 0, startMin: 0, endHour: 24, endMin: 0 }])
    expect(offerOffpeakRangesAt!(thursday)).toEqual([{ startHour: 23, startMin: 0, endHour: 6, endMin: 0 }])
  })

  it('ne transmet aucune règle à la courbe en HC_HP', async () => {
    const curve = await open(client, classic)
    expect(children.annual.mock.lastCall![0].selectedOffer).toMatchObject(classic)
    expect(curve.offerOffpeakRangesAt).toBeUndefined()
  })
})
