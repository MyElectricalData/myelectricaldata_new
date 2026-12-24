import type { ReactNode } from 'react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { renderHook } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import type { EnergyOffer } from '@/api/energy'
import { offersWithHistoryQueryOptions, providersQueryOptions } from '@/api/energyQueries'
import { useEuroOffers } from '../useEuroOffers'

const closed: EnergyOffer = {
  id: 'close', name: 'Tarif Bleu', provider_id: 'p1', offer_type: 'BASE', power_kva: 6,
  base_price: 0.1952, subscription_price: 15.47, is_active: false, valid_to: '2026-07-31T21:59:59Z',
}
const current = {
  ...closed, id: 'courante', base_price: 0.2001, is_active: true,
  valid_from: '2026-07-31T22:00:00Z', valid_to: undefined,
}
const future = { ...current, id: 'future', valid_from: '2027-01-01' }
const market = { ...current, id: 'marché', name: 'Zen Fixe' }
const marketClosed = { ...closed, id: 'marché-clos', name: 'Zen Fixe' }
const double = { ...current, id: 'hc-hp', offer_type: 'HC_HP', hc_price: 0.1, hp_price: 0.2 }
const offers = [closed, current, market, marketClosed, double]

function renderOffers(selected: EnergyOffer, comparison: EnergyOffer | null = null, history = offers) {
  const client = new QueryClient()
  client.setQueryData(providersQueryOptions().queryKey, [{ id: 'p1', name: 'EDF' }])
  client.setQueryData(offersWithHistoryQueryOptions().queryKey, history)
  return renderHook(() => useEuroOffers({ selectedOfferId: selected.id, comparisonOfferId: comparison?.id ?? null }), {
    wrapper: ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>,
  }).result.current
}

beforeEach(() => {
  vi.useFakeTimers({ toFake: ['Date'] })
  vi.setSystemTime(new Date('2026-12-24T12:00:00Z'))
})
afterEach(() => vi.useRealTimers())

describe('Offre affichée et historique réglementé', () => {
  it('retrouve la grille en vigueur et garde la sélection historique du PDL', () => {
    const result = renderOffers(closed, null, [...offers, future])
    expect(result.selectedOfferWithProvider?.id).toBe(closed.id)
    expect(result).toMatchObject({ isSelectedOfferClosed: false, offerInForce: { id: current.id, providerName: 'EDF' } })
  })

  it('retire les autres grilles de la chaîne du sélecteur, en gardant le PDL et le marché', () => {
    expect(renderOffers(closed).compatibleOffers.map(o => o.id).sort()).toEqual(['close', 'hc-hp', 'marché'])
  })

  it('signale toujours la clôture du PDL quand aucune grille ne couvre aujourd’hui', () => {
    expect(renderOffers(closed, null, [closed, future])).toMatchObject({ offerInForce: null, isSelectedOfferClosed: true })
  })

  it('conserve le signalement de clôture pour une offre de marché', () => {
    expect(renderOffers(marketClosed).isSelectedOfferClosed).toBe(true)
  })

  it.each([
    ['offre du PDL', closed, null],
    ['comparaison réglementée', marketClosed, current],
  ] as const)('renvoie la chaîne complète pour la sélection « %s »', (_, pdl, comparison) => {
    const result = renderOffers(pdl, comparison)
    expect(result).toMatchObject({ offerInForce: { id: current.id, providerName: 'EDF' } })
    expect(result).toHaveProperty('regulatedGrids')
    const { regulatedGrids } = result as typeof result & { regulatedGrids: EnergyOffer[] }
    expect(regulatedGrids.map(o => o.id).sort()).toEqual(['close', 'courante'])
  })

  it.each([
    ['marché du PDL', marketClosed, null],
    ['comparaison de marché', closed, market],
  ] as const)('ne fournit aucune grille pour la sélection « %s »', (_, pdl, comparison) => {
    expect(renderOffers(pdl, comparison)).toMatchObject({ regulatedGrids: [], offerInForce: null })
  })
})
