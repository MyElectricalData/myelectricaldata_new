import { zenFlexDateKey } from './zenFlex'

/**
 * Dates des grilles tarifaires, en jours de Paris.
 *
 * L'API rend des instants : une grille du 1er août débute à « 2026-07-31T22:00:00Z » (00:00 à Paris) et se
 * clôt à 23:59:59, heure de Paris. Couper la chaîne ou la lire dans le fuseau du navigateur donne la veille :
 * tout affichage, comparaison ou envoi d'un jour de grille passe par ici. Deux instants se comparent sans
 * conversion (periodsOverlap, isOfferExpired).
 */

/** Jour de Paris (AAAA-MM-JJ) d'une date seule ou d'un instant ISO ; '' si elle est vide ou illisible. */
export function parisDay(value?: string | null): string {
  const text = value?.trim() ?? ''
  // ISO seulement : new Date('01/08/2026') lirait le 8 janvier, sans erreur
  if (!/^\d{4}-\d{2}-\d{2}/.test(text)) return ''
  const literal = text.slice(0, 10)
  try {
    // Un jour inexistant (31 février) glisse au mois suivant ou lève une RangeError
    if (new Date(`${literal}T12:00:00Z`).toISOString().slice(0, 10) !== literal) return ''
    return zenFlexDateKey(text)
  } catch {
    return ''
  }
}

/** Jour de Paris en français, « 01/08/2026 » par défaut ; '' si la date est vide ou illisible. */
export function formatParisDay(value?: string | null, options: Intl.DateTimeFormatOptions = {}): string {
  const day = parisDay(value)
  return day && new Date(`${day}T12:00:00Z`).toLocaleDateString('fr-FR', { ...options, timeZone: 'UTC' })
}

/** Jour courant à Paris (AAAA-MM-JJ). */
export function parisToday(now: Date = new Date()): string {
  return zenFlexDateKey(now)
}
