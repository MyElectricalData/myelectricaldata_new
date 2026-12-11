import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, renderHook } from '@testing-library/react'
import { createElement, type ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { enedisApi } from '@/api/enedis'
import { toast } from '@/stores/notificationStore'
import type { PDL } from '@/types/api'
import { useUnifiedDataFetch } from '../useUnifiedDataFetch'

vi.mock('@/api/enedis', () => ({ enedisApi: {
  getConsumptionDaily: vi.fn(), getMaxPower: vi.fn(), getConsumptionDetailBatch: vi.fn(),
  getProductionDaily: vi.fn(), getProductionDetailBatch: vi.fn(),
} }))
vi.mock('@/stores/notificationStore', () => ({ toast: {
  success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn(), loading: vi.fn(() => 'id'), dismiss: vi.fn(),
} }))
vi.mock('@/utils/localSyncStatus', () => ({ loadLocalSyncStatus: vi.fn().mockResolvedValue(null) }))
vi.mock('../useCacheBroadcast', () => ({ useCacheBroadcast: () => ({ broadcast: vi.fn(), subscribe: vi.fn() }) }))

const prm = '12345678901234'
const pdl = { id: 'p1', usage_point_id: prm, has_consumption: true, has_production: false, is_active: true } as unknown as PDL

async function messagesPour(raison: string) {
  vi.mocked(enedisApi.getConsumptionDetailBatch).mockResolvedValue({
    success: false,
    error: { code: 'ENEDIS_RATE_LIMITED', message: 'quota', reason: raison, retry_at: '2026-12-03T07:00:00Z' },
  } as never)
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client }, children)
  const { result } = renderHook(() => useUnifiedDataFetch({ selectedPDL: prm, selectedPDLDetails: pdl, allPDLs: [pdl], pageContext: 'consumption' }), { wrapper })
  await act(async () => {
    await result.current.fetchAllData()
    vi.advanceTimersByTime(2000)
  })
  return [...vi.mocked(toast.warning).mock.calls, ...vi.mocked(toast.error).mock.calls].map(([message]) => String(message))
}

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date(2026, 11, 2, 10))
  vi.clearAllMocks()
  const complete = { success: true, data: { meter_reading: { usage_point_id: prm, start: '2026-12-01', end: '2026-12-01', reading_type: { unit: 'W', measurement_kind: 'CONS' }, interval_reading: [{ value: '100', date: '2026-12-01 12:00:00', interval_length: 'PT30M' }] } } }
  vi.mocked(enedisApi.getConsumptionDaily).mockResolvedValue(complete as never)
  vi.mocked(enedisApi.getMaxPower).mockResolvedValue(complete as never)
})
afterEach(() => vi.useRealTimers())

describe('MED-190 : cause du refus de quota', () => {
  it('explique que le budget historique privilégie les jours récents', async () => {
    const messages = await messagesPour('history_budget')
    expect(messages.some((message) => message.includes('jours récents'))).toBe(true)
  })

  it('ne présente pas le budget des courbes comme un premier import', async () => {
    const messages = await messagesPour('load_curve_budget')
    expect(messages.some((message) => message.includes('premier import'))).toBe(false)
    expect(messages.some((message) => /historique/i.test(message))).toBe(true)
  })
})
