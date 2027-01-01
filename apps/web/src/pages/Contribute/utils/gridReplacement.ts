// Remplacement d'une grille tarifaire ouverte par une grille importée plus récente (MED-53, issue #145)
//
// Les périodes se comparent bornes incluses (periodsOverlap) : l'ancienne grille se clôt à la veille
// du début de la nouvelle, sinon le contrôle de doublons les voit se chevaucher d'un jour. L'API
// stocke cette veille à 23:59:59 heure de Paris (end_of_day) : l'offre reste en vigueur toute la journée.

import type { EnergyOffer } from '@/api/energy'
import { parisDay } from '@/utils/offerDates'
import type { EditedOffersMap, NewPowerData } from '../types'
import { getCleanOfferName } from './offerPricing'

const nameKey = (name: string) => getCleanOfferName(name).toLowerCase()

/**
 * Offres que désigne un nom importé. Le nom exact prime ; à défaut, un nom approchant (l'un contient l'autre)
 * vaut s'il est seul et si le fichier ne le cite pas lui-même : « Flex Plus » n'écrase pas « Flex » quand les deux
 * sont importés.
 */
export function findOffersByName(offers: EnergyOffer[], offerName: string, fileNames: string[]): EnergyOffer[] {
  const name = nameKey(offerName)
  const exact = offers.filter(o => nameKey(o.name) === name)
  if (exact.length > 0) return exact
  const cited = new Set(fileNames.map(nameKey))
  const near = offers.filter(o => {
    const key = nameKey(o.name)
    return !cited.has(key) && (key.includes(name) || name.includes(key))
  })
  return new Set(near.map(o => nameKey(o.name))).size === 1 ? near : []
}

/** Veille du jour de Paris d'une date ('YYYY-MM-DD' ou instant ISO), au format 'YYYY-MM-DD'. */
export function dayBefore(date: string): string {
  // Calcul en UTC : ni fuseau du navigateur, ni changement d'heure
  const day = new Date(`${parisDay(date)}T00:00:00Z`)
  day.setUTCDate(day.getUTCDate() - 1)
  return day.toISOString().slice(0, 10)
}

/**
 * Offres de la grille ouverte que remplace une grille importée débutant le `importValidFrom`.
 *
 * `existingForType` : offres actives du fournisseur pour le type importé.
 * Rend toutes les puissances de la grille à clôturer, même celles absentes de l'import
 * (la nouvelle grille remplace l'ancienne en entier), ou [] s'il n'y a rien à remplacer.
 */
export function findOpenGridToClose(
  existingForType: EnergyOffer[],
  offerName: string,
  importValidFrom: string,
): EnergyOffer[] {
  // Dates comparées en jours de Paris 'YYYY-MM-DD', comme dayBefore : la base rend des instants
  const name = getCleanOfferName(offerName).toLowerCase()
  const importDay = parisDay(importValidFrom)
  // Une grille ouverte sans date de début (legacy) se clôt aussi, comme côté API
  return existingForType.filter(o =>
    !o.valid_to &&
    (!o.valid_from || parisDay(o.valid_from) < importDay) &&
    getCleanOfferName(o.name).toLowerCase() === name
  )
}

/**
 * Grille ouverte du même nom qui débute APRÈS la grille importée, s'il y en a une.
 *
 * Elle ne se clôt pas avant son début : l'import reste bloqué en doublon, et le message cite sa
 * date pour qu'on la corrige (ex. Enercoop, grille d'août saisie au 08/10, revue de la PR #158).
 */
export function findLaterOpenGrid(
  existingForType: EnergyOffer[],
  offerName: string,
  importValidFrom: string,
): EnergyOffer | undefined {
  const name = getCleanOfferName(offerName).toLowerCase()
  const importDay = parisDay(importValidFrom)
  return existingForType.find(o =>
    !o.valid_to &&
    !!o.valid_from &&
    parisDay(o.valid_from) > importDay &&
    getCleanOfferName(o.name).toLowerCase() === name
  )
}

/** Retire des dates de fin posées par l'import. Une date modifiée à la main depuis reste. */
export function removeClosures(editedOffers: EditedOffersMap, closures: Record<string, string>): EditedOffersMap {
  const result = { ...editedOffers }
  for (const [id, closeDate] of Object.entries(closures)) {
    if (result[id]?.valid_to !== closeDate) continue
    const rest = { ...result[id] }
    delete rest.valid_to
    if (Object.keys(rest).length > 0) result[id] = rest
    else delete result[id]
  }
  return result
}

/** Clôtures que plus aucune nouvelle puissance ne justifie une fois `removed` supprimée. */
export function orphanClosures(removed: NewPowerData, remaining: NewPowerData[]): Record<string, string> {
  return Object.fromEntries(
    Object.entries(removed.closures ?? {}).filter(([id, date]) => !remaining.some(p => p.closures?.[id] === date))
  )
}

// Clés « newpower-<index> » de la grille qui remplace l'offre, [] si sa clôture n'est pas liée
function replacementKeys(offerId: string, newPowers: NewPowerData[], editedOffers: EditedOffersMap): string[] {
  const closeDate = editedOffers[offerId]?.valid_to
  if (!closeDate) return []
  return newPowers.flatMap((p, i) => p.closures?.[offerId] === closeDate ? [`newpower-${i}`] : [])
}

/**
 * Exclusions réelles du récapitulatif : une clôture liée suit la nouvelle grille, retenue tant qu'une de ses
 * puissances l'est. Sans quoi l'offre resterait sans grille en vigueur. À lire par l'écran ET par l'envoi.
 */
export function effectiveExclusions(
  excluded: Set<string>,
  newPowers: NewPowerData[],
  editedOffers: EditedOffersMap,
): Set<string> {
  const result = new Set(excluded)
  for (const offerId of new Set(newPowers.flatMap(p => Object.keys(p.closures ?? {})))) {
    const keys = replacementKeys(offerId, newPowers, editedOffers)
    if (keys.length === 0) continue
    if (keys.every(key => excluded.has(key))) result.add(`modified-${offerId}`)
    else result.delete(`modified-${offerId}`)
  }
  return result
}

/** Exclut ou reprend des offres modifiées ; pour une clôture liée, toute la grille qui la remplace. */
export function setOffersExcluded(
  excluded: Set<string>,
  offerIds: string[],
  exclude: boolean,
  newPowers: NewPowerData[],
  editedOffers: EditedOffersMap,
): Set<string> {
  const result = new Set(excluded)
  for (const offerId of offerIds) {
    for (const key of [`modified-${offerId}`, ...replacementKeys(offerId, newPowers, editedOffers)]) {
      if (exclude) result.add(key)
      else result.delete(key)
    }
  }
  return result
}
