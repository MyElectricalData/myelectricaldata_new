import type { ReactNode } from 'react'
import { describe, it, expect } from 'vitest'
import { act, renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider, dehydrate, hydrate } from '@tanstack/react-query'
import type { APIResponse, EnedisMeasure } from '@/types/api'
import { buildMeasure } from '@/utils/enedisMeasure'
import { useConsumptionDetailCache, type ConsumptionDetailResponse } from '../useConsumptionDetailCache'

// MED-181, revue : deux cas limites de l'abonnement au cache.
// 1. La restauration du cache persisté (PersistQueryClientProvider, IndexedDB) est asynchrone : hydrate() construit
//    la requête AVEC ses données et n'émet que « added », jamais « updated ».
// 2. Au changement de PDL, aucun rendu ne doit exposer les relevés de l'ancien PDL (l'effet de récupération du
//    compte démo et le calcul des coûts lisent le résultat dans ce même rendu).

const PDL_A = '11111111111111'
const PDL_B = '22222222222222'

const response = (isoDay: string): APIResponse<EnedisMeasure> => ({
  success: true,
  data: buildMeasure([{ date: `${isoDay}T12:00:00`, value: 10_000 }], { grandeurMetier: 'CONS', unite: 'Wh' }),
  timestamp: '2026-11-28T12:00:00Z',
})

const newClient = () => new QueryClient({ defaultOptions: { queries: { retry: false } } })

const wrapperFor = (queryClient: QueryClient) =>
  function Wrapper({ children }: { children: ReactNode }) {
    return <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  }

describe('useConsumptionDetailCache : cas limites (MED-181, revue)', () => {
  it('voit une requête restaurée par hydrate() après le montage (événement « added » seul)', () => {
    const queryClient = newClient()
    const { result } = renderHook(() => useConsumptionDetailCache(PDL_A), { wrapper: wrapperFor(queryClient) })
    expect(result.current).toEqual([])

    // Restauration asynchrone du cache persisté : même chemin que PersistQueryClientProvider
    const persisted = newClient()
    persisted.setQueryData(['consumptionDetail', PDL_A], response('2026-03-01'))
    act(() => {
      hydrate(queryClient, dehydrate(persisted))
    })

    expect(result.current).toHaveLength(1)
    expect(result.current[0]?.data).toBeDefined()
  })

  it("ignore une requête ajoutée sans données (observateur monté) : pas de nouvel instantané inutile", () => {
    const queryClient = newClient()
    const { result } = renderHook(() => useConsumptionDetailCache(PDL_A), { wrapper: wrapperFor(queryClient) })
    const before = result.current

    act(() => {
      queryClient.getQueryCache().build(queryClient, { queryKey: ['consumptionDetail', PDL_A] })
    })

    expect(result.current).toBe(before)
  })

  it("n'expose jamais les relevés de l'ancien PDL après un changement de PDL (nouveau PDL déjà en cache)", () => {
    const queryClient = newClient()
    queryClient.setQueryData(['consumptionDetail', PDL_B], response('2026-03-01'))
    const rendered: Array<{ pdl: string; responses: ConsumptionDetailResponse[] }> = []
    const { rerender } = renderHook(
      ({ pdl }: { pdl: string }) => {
        const responses = useConsumptionDetailCache(pdl)
        rendered.push({ pdl, responses })
        return responses
      },
      { wrapper: wrapperFor(queryClient), initialProps: { pdl: PDL_A } },
    )

    rerender({ pdl: PDL_B })

    // Chaque rendu fait pour PDL_B, y compris le premier, doit déjà porter ses relevés
    const forB = rendered.filter((entry) => entry.pdl === PDL_B)
    expect(forB.length).toBeGreaterThan(0)
    forB.forEach((entry) => expect(entry.responses).toHaveLength(1))
  })

  it("n'expose jamais les relevés de l'ancien PDL après un changement de PDL (nouveau PDL vide)", () => {
    const queryClient = newClient()
    queryClient.setQueryData(['consumptionDetail', PDL_A], response('2026-03-01'))
    const rendered: Array<{ pdl: string; responses: ConsumptionDetailResponse[] }> = []
    const { rerender } = renderHook(
      ({ pdl }: { pdl: string }) => {
        const responses = useConsumptionDetailCache(pdl)
        rendered.push({ pdl, responses })
        return responses
      },
      { wrapper: wrapperFor(queryClient), initialProps: { pdl: PDL_A } },
    )
    expect(rendered[0].responses).toHaveLength(1)

    rerender({ pdl: PDL_B })

    const forB = rendered.filter((entry) => entry.pdl === PDL_B)
    expect(forB.length).toBeGreaterThan(0)
    forB.forEach((entry) => expect(entry.responses).toEqual([]))
  })
})
