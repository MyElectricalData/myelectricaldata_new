import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { offersWithHistoryQueryOptions } from '@/api/energyQueries'
import type { EnergyOffer } from '@/api/energy'

/**
 * Offre choisie pour le PDL (selected_offer_id), lue dans le catalogue AVEC historique : une grille close
 * (valid_to passé) reste trouvée (MED-67). Même entrée de cache que la page Euro. Jamais l'offre de
 * comparaison. null tant que le catalogue n'est pas arrivé, ou pour un id vide ou inconnu.
 */
export function useSelectedOffer(selectedOfferId: string | null | undefined): EnergyOffer | null {
  const { data: offers } = useQuery({
    ...offersWithHistoryQueryOptions(),
    staleTime: 5 * 60 * 1000,
    enabled: Boolean(selectedOfferId),
  })

  return useMemo(() => {
    if (!selectedOfferId || !Array.isArray(offers)) return null
    return offers.find(offer => offer.id === selectedOfferId) ?? null
  }, [selectedOfferId, offers])
}
