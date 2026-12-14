import type { ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import { renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { offersWithHistoryQueryOptions } from '@/api/energyQueries'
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
