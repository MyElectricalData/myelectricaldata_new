import { useMemo } from 'react'
import { ignoresPdlSeasons, isBasePricing, type OffpeakConfig } from '@/utils/offpeakHours'
import { meterOffpeakHours, offerOffpeakRule } from '@/utils/offerOffpeak'
import { isEjpTariff } from '@/utils/ejp'
import { useEjpCalendar } from '@/hooks/useEjpCalendar'
import { useSelectedOffer } from './useSelectedOffer'

interface KwhPdlDetails {
  selected_offer_id?: string | null
  pricing_option?: string | null
  offpeak_hours?: OffpeakConfig | null
}

/**
 * Heures creuses de la page Consommation kWh (MED-237), une seule source pour le déclencheur HC/HP,
 * les blocs de répartition et la courbe :
 * - offpeakHours : grille de l'offre Zen Flex ou Tempo choisie, sinon repli Tempo, sinon plages du PDL ;
 * - curveOffpeakHours : rien à tracer en Base, sauf offre choisie à plusieurs périodes (MED-293) ;
 * - offerOffpeakRangesAt : plages imposées par l'offre selon le jour (FlexiWatt 2 saisons, week-end, MED-313),
 *   undefined pour les autres ; offpeakHours est alors la saisie du compteur ;
 * - ejpCalendar : PDL en EJP (issue #299), sans heures creuses : ni plages du compteur ni règle d'offre. undefined pour
 *   les autres, null tant que le calendrier n'est pas arrivé ;
 * - ignoreSeasons : grille fixée par le fournisseur (Tempo ou Zen Flex).
 */
export function useKwhOffpeak(selectedPDLDetails: KwhPdlDetails | null | undefined) {
  const selectedOffer = useSelectedOffer(selectedPDLDetails?.selected_offer_id)
  const pricingOption = selectedPDLDetails?.pricing_option
  const pdlOffpeak = selectedPDLDetails?.offpeak_hours
  const isEjp = isEjpTariff(pricingOption, selectedOffer)
  const ejpCalendar = useEjpCalendar(isEjp)

  return useMemo(() => {
    const offpeakHours = meterOffpeakHours(pdlOffpeak ?? null, pricingOption, selectedOffer) as OffpeakConfig | null
    return {
      selectedOffer,
      offpeakHours,
      ejpCalendar,
      curveOffpeakHours: isEjp || isBasePricing(pricingOption, selectedOffer) ? undefined : offpeakHours ?? undefined,
      offerOffpeakRangesAt: offerOffpeakRule(selectedOffer)?.rangesAt,
      ignoreSeasons: ignoresPdlSeasons(pricingOption, selectedOffer),
    }
  }, [pdlOffpeak, pricingOption, selectedOffer, isEjp, ejpCalendar])
}
