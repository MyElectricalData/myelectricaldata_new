import type { ReactNode } from 'react'
import { describe, expect, it } from 'vitest'
import { act, renderHook, waitFor } from '@testing-library/react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { offersWithHistoryQueryOptions } from '@/api/energyQueries'
import { TEMPO_DEFAULT_OFFPEAK, ZEN_FLEX_DEFAULT_OFFPEAK } from '@/utils/offpeakHours'

// MED-237 : câblage de la page kWh. Le hook rend ce que la page passe au déclencheur HC/HP,
// aux blocs et à la courbe. Contrat : useKwhOffpeak(selectedPDLDetails) rend
// { selectedOffer, offpeakHours, curveOffpeakHours, offerOffpeakRangesAt, ignoreSeasons } avec
//  - selectedOffer : offre de selected_offer_id lue dans le catalogue AVEC historique (offres closes comprises), sinon null ;
//  - offpeakHours : effectiveOffpeakHours(offpeak_hours, pricing_option, selectedOffer) ;
//  - curveOffpeakHours : undefined pour une option BASE, sauf offre choisie à heures creuses (Zen Flex, Tempo, HC/HP :
//    MED-293), sinon offpeakHours (la courbe ne trace pas de zone HC en Base) ;
//  - ignoreSeasons : vrai pour une option Tempo, une offre Tempo choisie ou une offre Zen Flex.
const modules = import.meta.glob<{ useKwhOffpeak: (details: any) => any }>('../useKwhOffpeak.ts', { eager: true })
const zen = { id: 'zen', name: 'Zen Week-End - Option Flex', offer_type: 'SEASONAL', hc_schedules: null, valid_to: null }
const zenClosed = { ...zen, id: 'zen-closed', valid_to: '2020-01-01' }
const base = { id: 'base', name: 'Base', offer_type: 'BASE', valid_to: null }

// offers = null : catalogue pas encore arrivé (undefined prendrait la valeur par défaut)
function setup(initialDetails: any, offers: any[] | null = [zen, zenClosed, base]) {
  const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity, retry: false } } })
  if (offers) client.setQueryData(offersWithHistoryQueryOptions().queryKey, offers)
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>
  const useKwhOffpeak = modules['../useKwhOffpeak.ts']?.useKwhOffpeak
  expect(useKwhOffpeak, 'export useKwhOffpeak attendu').toBeTypeOf('function')
  const view = renderHook(({ details }) => useKwhOffpeak!(details), { wrapper, initialProps: { details: initialDetails } })
  return { client, ...view }
}

describe('useKwhOffpeak : offre Zen Flex', () => {
  it.each(['zen', 'zen-closed'])('applique la grille EDF à un PDL BASE dont l’offre est %s (offre close comprise)', id => {
    const { result } = setup({ selected_offer_id: id, pricing_option: 'BASE', offpeak_hours: null })
    expect(result.current.selectedOffer?.id).toBe(id)
    expect(result.current.offpeakHours).toBe(ZEN_FLEX_DEFAULT_OFFPEAK)
    expect(result.current.curveOffpeakHours).toBe(ZEN_FLEX_DEFAULT_OFFPEAK)
    expect(result.current.ignoreSeasons).toBe(true)
  })

  it('passe devant la plage Enedis d’un PDL HC_HP', () => {
    const { result } = setup({ selected_offer_id: 'zen', pricing_option: 'HC_HP', offpeak_hours: { ranges: ['22:00-06:00'], full_offpeak_weekdays: [5, 6] } })
    expect(result.current.offpeakHours).toBe(ZEN_FLEX_DEFAULT_OFFPEAK)
    expect(result.current.ignoreSeasons).toBe(true)
  })

  it('se met à jour quand le catalogue arrive après le premier rendu', async () => {
    const { result, client } = setup({ selected_offer_id: 'zen', pricing_option: 'HC_HP', offpeak_hours: { ranges: ['22:00-06:00'] } }, null)
    expect(result.current.selectedOffer).toBeNull()
    expect(result.current.offpeakHours).toEqual({ ranges: ['22:00-06:00'] })
    // React Query notifie ses observateurs hors du tour courant (notifyManager) : attendre le rendu
    act(() => { client.setQueryData(offersWithHistoryQueryOptions().queryKey, [zen, base] as any) })
    await waitFor(() => expect(result.current.offpeakHours).toBe(ZEN_FLEX_DEFAULT_OFFPEAK))
  })

  it('suit le changement d’offre du PDL', () => {
    const { result, rerender } = setup({ selected_offer_id: 'zen', pricing_option: 'HC_HP', offpeak_hours: { ranges: ['22:00-06:00'] } })
    expect(result.current.offpeakHours).toBe(ZEN_FLEX_DEFAULT_OFFPEAK)
    rerender({ details: { selected_offer_id: 'base', pricing_option: 'HC_HP', offpeak_hours: { ranges: ['22:00-06:00'] } } })
    expect(result.current.offpeakHours).toEqual({ ranges: ['22:00-06:00'] })
    expect(result.current.ignoreSeasons).toBe(false)
  })
})

describe('useKwhOffpeak : non-régression', () => {
  it('BASE sans offre Zen Flex : rien à tracer sur la courbe', () => {
    const { result } = setup({ selected_offer_id: 'base', pricing_option: 'BASE', offpeak_hours: { ranges: ['22:00-06:00'] } })
    expect(result.current.curveOffpeakHours).toBeUndefined()
    expect(result.current.ignoreSeasons).toBe(false)
  })

  it('PDL sans offre choisie : plage Enedis inchangée', () => {
    const config = { ranges: ['23:00-07:00'] }
    const { result } = setup({ selected_offer_id: null, pricing_option: 'HC_HP', offpeak_hours: config })
    expect(result.current.selectedOffer).toBeNull()
    expect(result.current.offpeakHours).toBe(config)
    expect(result.current.curveOffpeakHours).toBe(config)
  })

  it('Tempo sans plage : repli 22h-6h et saisons ignorées', () => {
    const { result } = setup({ selected_offer_id: 'base', pricing_option: 'TEMPO', offpeak_hours: null })
    expect(result.current.offpeakHours).toBe(TEMPO_DEFAULT_OFFPEAK)
    expect(result.current.ignoreSeasons).toBe(true)
  })

  it('HC_HP sans plage ni offre : pas de configuration', () => {
    const { result } = setup({ selected_offer_id: null, pricing_option: 'HC_HP', offpeak_hours: null })
    expect(result.current.offpeakHours).toBeNull()
  })
})

describe('useKwhOffpeak : offre qui impose ses heures creuses (MED-313)', () => {
  const weekend = { ...base, id: 'weekend', name: 'Zen Week-End Plus', offer_type: 'HC_WEEKEND' }

  // Option Tempo périmée et jours cochés sans plage : la saisie du compteur, pas le repli 22h-6h, comme la page Euro
  it.each(['TEMPO', 'BASE', 'HC_HP'])('garde la saisie du compteur pour la courbe en option %s', option => {
    const config = { ranges: [], full_offpeak_weekdays: [2] }
    const { result } = setup({ selected_offer_id: 'weekend', pricing_option: option, offpeak_hours: config }, [weekend])
    expect(result.current.offpeakHours).toBe(config)
    expect(result.current.curveOffpeakHours).toBe(config)
    expect(result.current.ignoreSeasons).toBe(false)
    expect(result.current.offerOffpeakRangesAt('2026-07-18')).toEqual([{ startHour: 0, startMin: 0, endHour: 24, endMin: 0 }])
    expect(result.current.offerOffpeakRangesAt('2026-07-16')).toBeNull()
  })

  it.each([zen, base])('ne transmet aucune règle pour $name', offre => {
    const { result } = setup({ selected_offer_id: offre.id, pricing_option: 'HC_HP', offpeak_hours: null })
    expect(result.current.offerOffpeakRangesAt).toBeUndefined()
  })
})

describe('courbe selon l’offre choisie', () => {
  const plages = { ranges: ['23:00-07:00'] }
  it.each([
    ['BASE', 'TEMPO', TEMPO_DEFAULT_OFFPEAK],
    ['BASE', 'HC_HP', plages],
    ['HC_HP', 'BASE', plages],
  ] as const)('option %s et offre %s', (option, type, attendu) => {
    const offre = { ...base, offer_type: type, name: type }
    const { result } = setup({ pricing_option: option, selected_offer_id: offre.id, offpeak_hours: plages }, [offre])
    expect(result.current.curveOffpeakHours).toBe(attendu)
  })
})
