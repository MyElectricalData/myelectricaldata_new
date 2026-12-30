import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { offersWithHistoryQueryOptions, providersQueryOptions } from '@/api/energyQueries'
import type { EnergyOffer } from '@/api/energy'

/** Offre du catalogue et nom de son fournisseur, undefined tant que les fournisseurs ne sont pas arrivés */
export type SelectedOffer = EnergyOffer & { providerName: string | undefined }

/**
 * Offre choisie pour le PDL (selected_offer_id), lue dans le catalogue AVEC historique : une grille close
 * (valid_to passé) reste trouvée (MED-67). Même entrée de cache que la page Euro. Jamais l'offre de
 * comparaison. Le nom du fournisseur décide de la règle d'heures creuses (offerOffpeakRule, MED-313). null tant que le catalogue n'est pas arrivé, ou pour un id vide ou inconnu.
 */
export function useSelectedOffer(selectedOfferId: string | null | undefined): SelectedOffer | null {
  const { data: offers } = useQuery({
    ...offersWithHistoryQueryOptions(),
    staleTime: 5 * 60 * 1000,
    enabled: Boolean(selectedOfferId),
  })
  const { data: providers } = useQuery({
    ...providersQueryOptions(),
    staleTime: 5 * 60 * 1000,
    enabled: Boolean(selectedOfferId),
  })

  return useMemo(() => {
    if (!selectedOfferId || !Array.isArray(offers)) return null
    const offer = offers.find(o => o.id === selectedOfferId)
    if (!offer) return null
    return { ...offer, providerName: providers?.find(p => p.id === offer.provider_id)?.name }
  }, [selectedOfferId, offers, providers])
}
