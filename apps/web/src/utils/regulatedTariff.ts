import type { EnergyOffer } from '@/api/energy'
import { zenFlexClock } from './zenFlex'

/**
 * Tarifs réglementés de vente (Tarif Bleu et Tempo d'EDF, MED-284), aligné sur le back-end
 * (services/regulated_tariff.py).
 *
 * Leurs prix changent par arrêté, sans action du client : chaque jour se chiffre avec la grille en vigueur
 * ce jour-là, et non avec la seule grille choisie sur le PDL. Une offre de marché garde ses prix.
 */

/** Prix au kWh qui rendent une grille utilisable, par type d'offre réglementée */
const REGULATED_PRICE_FIELDS: Readonly<Record<string, ReadonlyArray<keyof EnergyOffer>>> = {
  BASE: ['base_price'],
  HC_HP: ['hc_price', 'hp_price'],
  TEMPO: ['tempo_blue_hc', 'tempo_blue_hp', 'tempo_white_hc', 'tempo_white_hp', 'tempo_red_hc', 'tempo_red_hp'],
}

// Tempo se reconnaît au type : ses grilles successives s'appellent « Tarif Bleu » puis « Tempo »
const hasRegulatedName = (offer: EnergyOffer): boolean =>
  offer.offer_type === 'TEMPO' || (offer.offer_type in REGULATED_PRICE_FIELDS && offer.name === 'Tarif Bleu')

/** Offre au tarif réglementé : fournisseur EDF, « Tarif Bleu » en Base ou HC/HP, ou Tempo */
export function isRegulatedOffer(offer: EnergyOffer | null | undefined, providerName?: string | null): boolean {
  return !!offer && providerName === 'EDF' && hasRegulatedName(offer)
}

// L'API sert null pour une borne absente
const startOf = (offer: EnergyOffer): number => offer.valid_from ? new Date(offer.valid_from).getTime() : -Infinity
const endOf = (offer: EnergyOffer): number => offer.valid_to ? new Date(offer.valid_to).getTime() : Infinity

// Une grille close (inactive avec une date de fin) reste valable pour le passé ; une grille retirée sans date de
// fin, incomplète ou de durée nulle ne l'est jamais
const isUsableGrid = (offer: EnergyOffer): boolean =>
  (offer.is_active !== false || !!offer.valid_to)
  && startOf(offer) < endOf(offer)
  && REGULATED_PRICE_FIELDS[offer.offer_type].every(field => Number(offer[field]) > 0)

/** Grilles successives de l'offre réglementée : même fournisseur, même type, même puissance */
export function regulatedGrids(offer: EnergyOffer, offers: EnergyOffer[]): EnergyOffer[] {
  return offers.filter(o =>
    o.provider_id === offer.provider_id
    && o.offer_type === offer.offer_type
    && o.power_kva === offer.power_kva
    && hasRegulatedName(o)
    && isUsableGrid(o)
  )
}

// Midi à Paris : 10 h UTC en été, 11 h UTC en hiver, y compris les jours de changement d'heure
const parisNoon = (day: string): number => {
  const summerNoon = `${day}T10:00:00Z`
  return new Date(zenFlexClock(summerNoon).hour === 12 ? summerNoon : `${day}T11:00:00Z`).getTime()
}

/** Grille en vigueur le jour civil de Paris `day` (YYYY-MM-DD), la plus récente en cas de chevauchement */
export function gridForDay(grids: EnergyOffer[], day: string): EnergyOffer | null {
  const noon = parisNoon(day)
  return grids.reduce<EnergyOffer | null>((best, grid) => {
    if (startOf(grid) > noon || endOf(grid) < noon) return best
    if (!best || startOf(grid) > startOf(best)) return grid
    // Même début (grille republiée après une clôture) : celle qui finit le plus tard
    return startOf(grid) === startOf(best) && endOf(grid) > endOf(best) ? grid : best
  }, null)
}
