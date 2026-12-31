import type { ReactNode } from 'react'
import { afterEach, describe, expect, it, vi } from 'vitest'
import { renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { energyApi } from '@/api/energy'
import { offersWithHistoryQueryOptions, providersQueryOptions } from '@/api/energyQueries'
import { useSelectedOffer as useSelectedOfferDirect } from '../useSelectedOffer'
const modules = import.meta.glob<{ useSelectedOffer: (id: string | null | undefined) => unknown }>('../useSelectedOffer.ts', { eager: true })

const offers = [
  { id: 'active', name: 'Active', offer_type: 'BASE', valid_to: null },
  { id: 'closed', name: 'Clôturée', offer_type: 'ZEN_FLEX', valid_to: '2020-01-01' },
]
function selected(id: string | null | undefined) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  client.setQueryData(offersWithHistoryQueryOptions().queryKey, offers as any)
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  const useSelectedOffer = modules['../useSelectedOffer.ts']?.useSelectedOffer
  expect(useSelectedOffer, 'export useSelectedOffer attendu').toBeTypeOf('function')
  return renderHook(() => useSelectedOffer!(id), { wrapper }).result.current
}
describe('useSelectedOffer avec historique', () => {
  it('rend l’offre sélectionnée', () => expect(selected('active')).toEqual(offers[0]))
  it('rend une offre clôturée', () => expect(selected('closed')).toEqual(offers[1]))
  it.each(['', 'inconnu', null, undefined])('rend null pour %j', id => expect(selected(id)).toBeNull())
})

describe('useSelectedOffer, nom du fournisseur', () => {
  afterEach(() => vi.restoreAllMocks())
  const offer = { id: 'ohm', provider_id: 'p1', name: 'Week-end', offer_type: 'HC_NUIT_WEEKEND', valid_to: null }

  function mount(providers?: Array<{ id: string; name: string }>) {
    const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
    client.setQueryData(offersWithHistoryQueryOptions().queryKey, [offer] as any)
    if (providers) client.setQueryData(providersQueryOptions().queryKey, providers as any)
    const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
    return renderHook(() => useSelectedOfferDirect('ohm'), { wrapper }).result
  }

  it('undefined pendant le chargement, null une fois la requête en échec', async () => {
    vi.spyOn(energyApi, 'getProviders').mockRejectedValue(new Error('réseau'))
    const result = mount()
    expect(result.current?.providerName).toBeUndefined()
    await waitFor(() => expect(result.current?.providerName).toBeNull())
  })
  it('null quand le catalogue ne connaît pas ce fournisseur', () => {
    expect(mount([{ id: 'p2', name: 'EDF' }]).current?.providerName).toBeNull()
  })
  it('son nom quand il est connu', () => {
    expect(mount([{ id: 'p1', name: 'OHM' }]).current?.providerName).toBe('OHM')
  })
})
