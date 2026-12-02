import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest'
import { renderHook, act } from '@testing-library/react'
import { createElement, type ReactNode } from 'react'
import { QueryClient, QueryClientProvider, QueryObserver } from '@tanstack/react-query'
import { enedisApi } from '@/api/enedis'
import { toast } from '@/stores/notificationStore'
import { useDataFetchStore } from '@/stores/dataFetchStore'
import { getReadings, mergeMeasures } from '@/utils/enedisMeasure'
import { useUnifiedDataFetch } from '../useUnifiedDataFetch'
import type { PDL } from '@/types/api'

// MED-137 (issue #235) : une réponse partielle ou refusée par Enedis ne doit jamais finir en
// « Données mises en cache avec succès ! » ni en toast de succès de la série.

vi.mock('@/api/enedis', () => ({
  enedisApi: {
    getConsumptionDaily: vi.fn(),
    getMaxPower: vi.fn(),
    getConsumptionDetailBatch: vi.fn(),
    getProductionDaily: vi.fn(),
    getProductionDetailBatch: vi.fn(),
  },
}))
vi.mock('@/stores/notificationStore', () => ({
  toast: { success: vi.fn(), error: vi.fn(), warning: vi.fn(), info: vi.fn(), loading: vi.fn(() => 'id'), dismiss: vi.fn() },
}))
vi.mock('@/utils/localSyncStatus', () => ({ loadLocalSyncStatus: vi.fn().mockResolvedValue(null) }))
const broadcast = vi.fn()
vi.mock('../useCacheBroadcast', () => ({ useCacheBroadcast: () => ({ broadcast, subscribe: vi.fn() }) }))

const PRM = '12345678901234'
const consoPdl = { id: 'p1', usage_point_id: PRM, has_consumption: true, has_production: false, is_active: true } as unknown as PDL
const prodPdl = { id: 'p2', usage_point_id: PRM, has_consumption: false, has_production: true, is_active: true } as unknown as PDL

// Heure de reprise renvoyée par la passerelle (UTC) : 07:00 UTC, affichée à l'heure LOCALE de l'utilisateur
const RETRY_AT = '2026-12-03T07:00:00Z'
const pad = (n: number) => String(n).padStart(2, '0')
const localRetry = () => {
  const d = new Date(RETRY_AT)
  return new RegExp(`${pad(d.getHours())}\\s?[h:]\\s?${pad(d.getMinutes())}`)
}

/** Une mesure à un point par jour, du plus ancien (end - days + 1) à `end` inclus */
function curve(days: number, end = '2026-12-01', code: 'CONS' | 'PROD' = 'CONS') {
  const last = new Date(`${end}T12:00:00Z`)
  const interval_reading = Array.from({ length: days }, (_, i) => {
    const day = new Date(last.getTime() - (days - 1 - i) * 86_400_000).toISOString().slice(0, 10)
    return { value: '100', date: `${day} 12:00:00`, interval_length: 'PT30M' }
  })
  return {
    meter_reading: {
      usage_point_id: PRM,
      start: interval_reading[0].date.slice(0, 10),
      end,
      reading_type: { unit: 'W', measurement_kind: code },
      interval_reading,
    },
  }
}

const complete = (days = 3) => ({ success: true, data: curve(days) })
const partial = (days: number) => ({
  success: true,
  data: curve(days),
  error: {
    code: 'PARTIAL_DATA',
    message: 'Enedis refused the request (HTTP 429). Returning cached readings only.',
    retry_at: RETRY_AT,
    reason: 'enedis_429',
  },
})
const refused = (code: 'ENEDIS_RATE_LIMITED' | 'ENEDIS_ACCESS_DENIED') => ({
  success: false,
  error: { code, message: code === 'ENEDIS_RATE_LIMITED' ? 'Enedis rate limit reached (HTTP 429). Try again later.' : 'Enedis denied access to this usage point (HTTP 403).', retry_at: code === 'ENEDIS_RATE_LIMITED' ? RETRY_AT : null, reason: 'enedis_429' },
})

let queryClient: QueryClient

const render = (pdl: PDL, pageContext: 'consumption' | 'production') => {
  queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }) => createElement(QueryClientProvider, { client: queryClient }, children)
  return renderHook(
    () => useUnifiedDataFetch({ selectedPDL: PRM, selectedPDLDetails: pdl, allPDLs: [pdl], pageContext }),
    { wrapper },
  )
}

async function run(pdl: PDL = consoPdl, pageContext: 'consumption' | 'production' = 'consumption') {
  const { result } = render(pdl, pageContext)
  await act(async () => {
    await result.current.fetchAllData()
    vi.advanceTimersByTime(2000)
  })
}

/** Messages de tous les toasts d'un niveau */
const messages = (fn: unknown) => vi.mocked(fn as (m: string) => void).mock.calls.map((c) => String(c[0]))
const shown = () => [...messages(toast.warning), ...messages(toast.error)]
const consumption = () => useDataFetchStore.getState().loadingStatus.consumption

beforeEach(() => {
  vi.useFakeTimers()
  vi.setSystemTime(new Date(2026, 11, 2, 10, 0, 0))
  vi.clearAllMocks()
  vi.mocked(enedisApi.getConsumptionDaily).mockResolvedValue(complete() as never)
  vi.mocked(enedisApi.getMaxPower).mockResolvedValue(complete() as never)
  vi.mocked(enedisApi.getConsumptionDetailBatch).mockResolvedValue(complete() as never)
  vi.mocked(enedisApi.getProductionDaily).mockResolvedValue(complete() as never)
  vi.mocked(enedisApi.getProductionDetailBatch).mockResolvedValue(complete() as never)
})

afterEach(() => {
  vi.useRealTimers()
})

describe('MED-137 : tout est complet, rien ne change', () => {
  it('annonce le succès de la série et la mise en cache', async () => {
    await run()

    expect(messages(toast.success).some((m) => m.includes('Consommation détaillée'))).toBe(true)
    expect(messages(toast.success).some((m) => m.includes('mises en cache avec succès'))).toBe(true)
    expect(toast.warning).not.toHaveBeenCalled()
    expect(consumption().detail).toBe('success')
  })

  it('une réponse complète remplace la série en cache', async () => {
    const { result } = render(consoPdl, 'consumption')
    queryClient.setQueryData(['consumptionDetail', PRM], { success: true, data: curve(10, '2026-11-20') })

    await act(async () => {
      await result.current.fetchAllData()
      vi.advanceTimersByTime(2000)
    })

    const cached = queryClient.getQueryData<{ data: never }>(['consumptionDetail', PRM])!
    expect(getReadings(cached.data)).toHaveLength(3)
  })
})

describe('MED-137 : courbe partielle (success + PARTIAL_DATA), conso', () => {
  beforeEach(() => {
    vi.mocked(enedisApi.getConsumptionDetailBatch).mockResolvedValue(partial(1) as never)
  })

  it("avertit au lieu d'annoncer le succès de la série", async () => {
    await run()

    expect(messages(toast.success).some((m) => m.includes('Consommation détaillée'))).toBe(false)
    expect(messages(toast.warning).some((m) => m.includes('1 jour'))).toBe(true)
  })

  it("l'avertissement donne l'heure de reprise, à l'heure locale", async () => {
    await run()

    expect(messages(toast.warning).some((m) => localRetry().test(m))).toBe(true)
  })

  it('la série reste en état non complet (jamais success)', async () => {
    await run()

    expect(consumption().detail).not.toBe('success')
  })

  it('pas de « mis en cache avec succès » alors que la courbe est incomplète', async () => {
    await run()

    expect(messages(toast.success).some((m) => m.includes('cache'))).toBe(false)
  })

  it('garde les jours déjà obtenus : la courbe partielle est stockée', async () => {
    const { result } = render(consoPdl, 'consumption')
    await act(async () => {
      await result.current.fetchAllData()
      vi.advanceTimersByTime(2000)
    })

    const cached = queryClient.getQueryData<{ data: never }>(['consumptionDetail', PRM])!
    expect(getReadings(cached.data)).toHaveLength(1)
  })

  it('une réponse partielle ne réduit pas un historique plus long déjà en cache', async () => {
    const { result } = render(consoPdl, 'consumption')
    // 100 jours déjà en cache (jusqu'au 30/11) ; la passerelle ne rend que le 01/12
    queryClient.setQueryData(['consumptionDetail', PRM], { success: true, data: curve(100, '2026-11-30') })
    vi.mocked(enedisApi.getConsumptionDetailBatch).mockResolvedValue(partial(1) as never)

    await act(async () => {
      await result.current.fetchAllData()
      vi.advanceTimersByTime(2000)
    })

    const cached = queryClient.getQueryData<{ data: never }>(['consumptionDetail', PRM])!
    const days = new Set(getReadings(cached.data).map((r) => r.date.split(' ')[0]))
    expect(days.size).toBe(101)
    expect(days.has('2026-12-01')).toBe(true)
    expect(days.has('2026-08-23')).toBe(true)
  })
})

describe('MED-137 : courbe refusée par Enedis (aucune mesure), conso', () => {
  it('ENEDIS_RATE_LIMITED : avertit avec l’heure de reprise, sans toast de succès', async () => {
    vi.mocked(enedisApi.getConsumptionDetailBatch).mockResolvedValue(refused('ENEDIS_RATE_LIMITED') as never)

    await run()

    expect(shown().some((m) => localRetry().test(m))).toBe(true)
    expect(messages(toast.success).some((m) => m.includes('Consommation détaillée'))).toBe(false)
    expect(messages(toast.success).some((m) => m.includes('cache'))).toBe(false)
    expect(consumption().detail).toBe('error')
  })
})

describe('MED-137 : tout est refusé par Enedis', () => {
  it("aucun toast ne parle de mise en cache quand rien n'a été écrit", async () => {
    vi.mocked(enedisApi.getConsumptionDaily).mockResolvedValue(refused('ENEDIS_RATE_LIMITED') as never)
    vi.mocked(enedisApi.getMaxPower).mockResolvedValue(refused('ENEDIS_RATE_LIMITED') as never)
    vi.mocked(enedisApi.getConsumptionDetailBatch).mockResolvedValue(refused('ENEDIS_RATE_LIMITED') as never)

    await run()

    const all = [toast.success, toast.info, toast.warning, toast.error, toast.loading].flatMap((fn) => messages(fn))
    expect(all.some((m) => /cache/i.test(m))).toBe(false)
    expect(shown().some((m) => /aucune donnée/i.test(m))).toBe(true)
  })
})

describe('MED-137 : quotidien et puissance max, plus de silence', () => {
  it('quotidien ENEDIS_RATE_LIMITED : signalé', async () => {
    vi.mocked(enedisApi.getConsumptionDaily).mockResolvedValue(refused('ENEDIS_RATE_LIMITED') as never)

    await run()

    expect(shown().some((m) => /quotidienn/i.test(m))).toBe(true)
    expect(consumption().daily).toBe('error')
  })

  it('puissance max ENEDIS_ACCESS_DENIED : signalée', async () => {
    vi.mocked(enedisApi.getMaxPower).mockResolvedValue(refused('ENEDIS_ACCESS_DENIED') as never)

    await run()

    expect(shown().some((m) => /puissance/i.test(m))).toBe(true)
    expect(consumption().powerMax).toBe('error')
  })

  it('quotidien partiel (success + PARTIAL_DATA) : avertit, pas de succès final', async () => {
    vi.mocked(enedisApi.getConsumptionDaily).mockResolvedValue(partial(2) as never)

    await run()

    expect(messages(toast.warning).some((m) => /quotidienn/i.test(m))).toBe(true)
    expect(consumption().daily).not.toBe('success')
    expect(messages(toast.success).some((m) => m.includes('cache'))).toBe(false)
  })
})

describe('MED-137 : production', () => {
  it('courbe de production partielle : avertit, pas de toast de succès de la série', async () => {
    vi.mocked(enedisApi.getProductionDetailBatch).mockResolvedValue(partial(1) as never)

    await run(prodPdl, 'production')

    expect(messages(toast.success).some((m) => m.includes('Production détaillée'))).toBe(false)
    expect(messages(toast.warning).some((m) => m.includes('1 jour'))).toBe(true)
    expect(messages(toast.success).some((m) => m.includes('cache'))).toBe(false)
  })

  it('production quotidienne refusée par Enedis : signalée', async () => {
    vi.mocked(enedisApi.getProductionDaily).mockResolvedValue(refused('ENEDIS_RATE_LIMITED') as never)

    await run(prodPdl, 'production')

    expect(shown().some((m) => /quotidienn/i.test(m))).toBe(true)
  })
})

describe('MED-137 : les autres onglets sont prévenus quand la courbe partielle a été écrite', () => {
  it('CACHE_UPDATED part même si le résultat est partiel', async () => {
    vi.mocked(enedisApi.getConsumptionDetailBatch).mockResolvedValue(partial(1) as never)

    await run()

    expect(broadcast).toHaveBeenCalledWith(expect.objectContaining({ type: 'CACHE_UPDATED' }))
  })
})

describe('MED-137 (revue) : la requête de la page ne défait pas la série fusionnée', () => {
  it('un refetch de la page, lancé par l\'invalidation et terminé après la fusion, ne remplace pas la série', async () => {
    const { result } = render(consoPdl, 'consumption')
    const key = ['consumptionDaily', PRM]
    // 100 jours déjà en cache (jusqu'au 30/11) ; la passerelle ne rend que le 01/12 (partiel)
    queryClient.setQueryData(key, { success: true, data: curve(100, '2026-11-30') })
    vi.mocked(enedisApi.getConsumptionDaily).mockResolvedValue(partial(1) as never)

    // La page : observateur actif de la même clé, dont la queryFn rappelle l'API (réponse brute partielle)
    let finishPageRefetch: (value: unknown) => void = () => undefined
    const pageQueryFn = vi.fn(() => new Promise((resolve) => { finishPageRefetch = resolve }))
    const observer = new QueryObserver(queryClient, { queryKey: key, queryFn: pageQueryFn, staleTime: Infinity })
    const unsubscribe = observer.subscribe(() => undefined)

    await act(async () => {
      await result.current.fetchAllData()
      vi.advanceTimersByTime(2000)
    })
    // L'invalidation a bien relancé la requête de la page, et elle n'est pas encore terminée
    expect(pageQueryFn).toHaveBeenCalled()

    await act(async () => {
      finishPageRefetch(partial(1))
    })
    unsubscribe()

    const cached = queryClient.getQueryData<{ data: never }>(key)!
    const days = new Set(getReadings(cached.data).map((r) => r.date.split(' ')[0]))
    expect(days.size).toBe(101)
    expect(days.has('2026-12-01')).toBe(true)
    expect(days.has('2026-08-23')).toBe(true)
  })
})

describe('MED-137 (revue) : mergeMeasures et changement de pas du compteur', () => {
  const measure = (pas: string, date: string, v: string) => ({
    pas,
    grandeur: [{ grandeurMetier: 'CONS', grandeurPhysique: 'PA', unite: 'W', points: [{ d: date, v }] }],
  })
  const options = { grandeurMetier: 'CONS' as const, unite: 'W', start: '2026-11-01', end: '2026-12-01' }

  it('fige le pas de chaque point quand le pas global change (PT30M puis PT10M)', () => {
    const merged = mergeMeasures(measure('PT30M', '2026-11-30 12:00:00', '100'), measure('PT10M', '2026-12-01 12:00:00', '200'), options)

    const byDate = Object.fromEntries(getReadings(merged).map((r) => [r.date, r.interval_length]))
    expect(byDate['2026-11-30 12:00:00']).toBe('PT30M')
    expect(byDate['2026-12-01 12:00:00']).toBe('PT10M')
  })

  it('ne touche pas au format stocké quand le pas est le même', () => {
    const merged = mergeMeasures(measure('PT30M', '2026-11-30 12:00:00', '100'), measure('PT30M', '2026-12-01 12:00:00', '200'), options)

    expect(getReadings(merged).every((r) => r.interval_length === undefined)).toBe(true)
  })
})
