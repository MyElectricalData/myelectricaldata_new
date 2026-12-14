import { useMemo } from 'react'
import { effectiveOffpeakHours, ignoresPdlSeasons, type OffpeakConfig } from '@/utils/offpeakHours'
import { isZenFlexOffer } from '@/utils/zenFlex'
import { useSelectedOffer } from './useSelectedOffer'

interface KwhPdlDetails {
  selected_offer_id?: string | null
  pricing_option?: string | null
  offpeak_hours?: OffpeakConfig | null
}

/**
 * Heures creuses de la page Consommation kWh (MED-237), une seule source pour le déclencheur HC/HP,
 * les blocs de répartition et la courbe :
 * - offpeakHours : grille de l'offre Zen Flex choisie, sinon repli Tempo, sinon plages du PDL ;
 * - curveOffpeakHours : rien à tracer en Base, sauf offre Zen Flex (sa grille s'applique quand même) ;
 * - ignoreSeasons : grille fixée par le fournisseur (Tempo ou Zen Flex).
 */
export function useKwhOffpeak(selectedPDLDetails: KwhPdlDetails | null | undefined) {
  const selectedOffer = useSelectedOffer(selectedPDLDetails?.selected_offer_id)
  const pricingOption = selectedPDLDetails?.pricing_option
  const pdlOffpeak = selectedPDLDetails?.offpeak_hours

  return useMemo(() => {
    const offpeakHours = effectiveOffpeakHours(pdlOffpeak ?? null, pricingOption, selectedOffer) as OffpeakConfig | null
    const isZenFlex = isZenFlexOffer(selectedOffer)
    return {
      selectedOffer,
      offpeakHours,
      curveOffpeakHours: pricingOption === 'BASE' && !isZenFlex ? undefined : offpeakHours ?? undefined,
      ignoreSeasons: ignoresPdlSeasons(pricingOption, selectedOffer),
    }
  }, [pdlOffpeak, pricingOption, selectedOffer])
}
