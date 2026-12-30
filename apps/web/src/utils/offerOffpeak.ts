/**
 * Heures creuses imposées par l'offre un jour donné (FlexiWatt 2 saisons, offres de week-end), partagées par la
 * page Euro et la page kWh pour qu'elles donnent les mêmes kWh HC et HP (MED-313).
 * Zen Flex et Tempo n'y sont pas : leur grille ne dépend pas du jour, chaque page l'applique déjà.
 */
import type { OffpeakOffer, OffpeakRange } from './offpeakHours'
import { enercoopOffpeakRanges, isEnercoopTwoSeasonsOffer } from './simulatorSeasonal'
import { weekendOffpeakRanges, weekendRuleOf } from './simulatorWeekend'
import { isZenFlexOffer, zenFlexDateKey } from './zenFlex'

/** Offre choisie et nom de son fournisseur, undefined tant que les fournisseurs ne sont pas chargés */
export interface OfferWithProvider extends OffpeakOffer {
  providerName?: string | null
}

export interface OfferOffpeakRule {
  kind: 'two_seasons' | 'weekend'
  /** Heures creuses de semaine : selon la saison, 23h-6h fixées par le fournisseur, ou celles du compteur */
  weekday: 'season' | 'night' | 'meter'
  /** Jours fériés nationaux entièrement creux, comme le week-end */
  holidays: boolean
  /** Plages imposées ce jour-là (jour, ou date et heure d'un relevé) ; null : celles du compteur */
  rangesAt: (day: string) => OffpeakRange[] | null
}

/**
 * Règle d'une offre qui impose ses heures creuses, null pour les autres. Une offre au prix unique du jour
 * (BASE_WEEKEND) n'en a pas : sa répartition suit le compteur, comme dans les exports.
 */
export function offerOffpeakRule(offer: OfferWithProvider | null | undefined): OfferOffpeakRule | null {
  if (!offer || isZenFlexOffer(offer)) return null
  if (isEnercoopTwoSeasonsOffer({ name: offer.name ?? '', offer_type: offer.offer_type }, offer.providerName)) {
    // Toujours ramené au jour : avec une date et heure, le week-end ne serait jamais reconnu
    return { kind: 'two_seasons', weekday: 'season', holidays: true, rangesAt: day => enercoopOffpeakRanges(zenFlexDateKey(day)) }
  }
  const rule = weekendRuleOf(offer, offer.providerName)
  if (rule?.kind !== 'hc') return null
  return {
    kind: 'weekend',
    weekday: rule.weekday,
    holidays: rule.holidays,
    rangesAt: day => weekendOffpeakRanges(rule, zenFlexDateKey(day)),
  }
}
