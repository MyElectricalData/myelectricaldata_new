import { useMemo } from 'react'
import { useQuery } from '@tanstack/react-query'
import { offersWithHistoryQueryOptions, providersQueryOptions } from '@/api/energyQueries'
import type { EnergyOffer } from '@/api/energy'
import { isOfferExpired } from '@/utils/offers'
import { gridForDay, isRegulatedOffer, regulatedGrids as findRegulatedGrids } from '@/utils/regulatedTariff'
import { zenFlexDateKey } from '@/utils/zenFlex'
import type { SelectedOfferWithProvider } from '../types/euro.types'

// Référence stable : une offre de marché ne doit pas relancer le calcul des coûts à chaque rendu
const NO_GRIDS: EnergyOffer[] = []

const gridsOf = (offer: SelectedOfferWithProvider | null, offers: EnergyOffer[]): EnergyOffer[] =>
  offer && isRegulatedOffer(offer, offer.providerName) ? findRegulatedGrids(offer, offers) : NO_GRIDS

interface UseEuroOffersParams {
  selectedOfferId: string | null | undefined
  comparisonOfferId: string | null
}

export function useEuroOffers({ selectedOfferId, comparisonOfferId }: UseEuroOffersParams) {
  // Fetch providers
  const { data: providersData } = useQuery({
    ...providersQueryOptions(),
    staleTime: 5 * 60 * 1000,
  })

  // Fetch all offers, closed ones included: the PDL's offer may have a valid_to in the past (MED-67)
  const { data: offersData, isLoading: isLoadingOffers } = useQuery({
    ...offersWithHistoryQueryOptions(),
    staleTime: 5 * 60 * 1000,
  })

  const providers = useMemo(() => providersData || [], [providersData])
  const allOffers = useMemo(() => offersData || [], [offersData])

  // Get selected offer with provider name
  const selectedOfferWithProvider = useMemo((): SelectedOfferWithProvider | null => {
    if (!selectedOfferId) return null

    const offer = allOffers.find(o => o.id === selectedOfferId)
    if (!offer) return null

    const provider = providers.find(p => p.id === offer.provider_id)

    return {
      ...offer,
      providerName: provider?.name || 'Fournisseur inconnu'
    }
  }, [selectedOfferId, allOffers, providers])

  // Get comparison offer (for display only, doesn't change PDL's main offer)
  const comparisonOfferWithProvider = useMemo((): SelectedOfferWithProvider | null => {
    if (!comparisonOfferId) return null

    const offer = allOffers.find(o => o.id === comparisonOfferId)
    if (!offer) return null

    const provider = providers.find(p => p.id === offer.provider_id)

    return {
      ...offer,
      providerName: provider?.name || 'Fournisseur inconnu'
    }
  }, [comparisonOfferId, allOffers, providers])

  // Tarif réglementé (MED-284) : grilles successives de l'offre du PDL (clôture, sélecteur) et de l'offre affichée
  // (calcul, carte), qui diffèrent en mode comparaison
  const pdlGrids = useMemo(() => gridsOf(selectedOfferWithProvider, allOffers), [selectedOfferWithProvider, allOffers])
  const regulatedGrids = useMemo(
    () => comparisonOfferWithProvider ? gridsOf(comparisonOfferWithProvider, allOffers) : pdlGrids,
    [comparisonOfferWithProvider, allOffers, pdlGrids]
  )
  const today = zenFlexDateKey(new Date())

  // Grille en vigueur aujourd'hui pour l'offre affichée ; null hors tarif réglementé ou sans grille à ce jour
  const offerInForce = useMemo((): SelectedOfferWithProvider | null => {
    const grid = gridForDay(regulatedGrids, today)
    return grid && {
      ...grid,
      providerName: (comparisonOfferWithProvider ?? selectedOfferWithProvider)?.providerName
    }
  }, [regulatedGrids, today, comparisonOfferWithProvider, selectedOfferWithProvider])

  // Un PDL au tarif réglementé resté sur une ancienne grille suit la nouvelle : son offre n'est pas close
  const isSelectedOfferClosed = !!selectedOfferWithProvider
    && isOfferExpired(selectedOfferWithProvider)
    && !gridForDay(pdlGrids, today)

  // Filter compatible offers for comparison: current offers with the same power_kva as the selected
  // offer, plus the PDL's own offer even when closed (kept as "Actuelle" in the dropdown). The other grids of a
  // regulated PDL offer are left out: they are the same offer, already priced day by day
  const compatibleOffers = useMemo(() => {
    const power = selectedOfferWithProvider?.power_kva
    return allOffers.filter(o => {
      if (o.id === selectedOfferId) return true
      if (isOfferExpired(o) || pdlGrids.includes(o)) return false
      return !power || o.power_kva === power
    })
  }, [allOffers, selectedOfferId, selectedOfferWithProvider?.power_kva, pdlGrids])

  return {
    providers,
    isLoadingOffers,
    selectedOfferWithProvider,
    comparisonOfferWithProvider,
    compatibleOffers,
    isSelectedOfferClosed,
    regulatedGrids,
    offerInForce,
  }
}
