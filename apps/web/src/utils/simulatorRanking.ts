/**
 * Classement du simulateur (MED-264, issue #286) : une offre Tempo dont un jour n'a pas de
 * couleur, ou EJP dont un jour manque au calendrier d'EDF (issue #299), n'a pas de prix fiable.
 * Elle sort du classement (liste à part), pour ne jamais devenir la meilleure offre de l'écran ou
 * de la synthèse PDF.
 */

/** Coût simulé d'une offre et nombre éventuel de jours sans couleur. */
export interface RankableResult {
  offerName: string
  totalCost: number
  uncoloredDays?: number
}

/**
 * Classe les offres chiffrables par coût croissant sans modifier l'entrée.
 * Dès un jour sans couleur, range l'offre à part, par nom selon l'ordre alphabétique français.
 */
export function partitionSimulationResults<T extends RankableResult>(
  results: T[],
): { ranked: T[]; unpriceable: T[] } {
  const ranked = results.filter(result => !isUnpriceable(result)).sort((a, b) => a.totalCost - b.totalCost)
  const unpriceable = results.filter(isUnpriceable).sort((a, b) => a.offerName.localeCompare(b.offerName, 'fr'))
  return { ranked, unpriceable }
}

/** Vrai dès un jour sans couleur : le coût de l'offre ne peut pas être calculé. */
export function isUnpriceable(result: RankableResult): boolean {
  return (result.uncoloredDays ?? 0) > 0
}

/** Renvoie la première et la dernière offre classées et la différence de leurs coûts, ou null si le classement est vide. */
export function rankingSummary<T extends RankableResult>(
  ranked: T[],
): { best: T; worst: T; savings: number } | null {
  if (ranked.length === 0) return null
  const best = ranked[0]
  const worst = ranked[ranked.length - 1]
  return { best, worst, savings: worst.totalCost - best.totalCost }
}

/** Champs d'une offre qui disent si son prix dépend des couleurs Tempo ou du calendrier EJP. */
export interface ColorDependentOffer {
  /** Type effectif du simulateur (ZEN_FLEX pour les offres Option Flex) */
  offerType: string
  ejp_normal?: number | null
  ejp_peak?: number | null
  hc_price_winter?: number | null
  hp_price_winter?: number | null
  peak_day_price?: number | null
}

/**
 * Jours inconnus qui empêchent de chiffrer l'offre : tous les jours sans couleur pour Tempo ; les
 * seuls jours de saison (1er novembre au 31 mars) pour les offres saisonnières à prix de jour de
 * pointe, qui prennent les jours rouges Tempo comme proxy ; les jours absents du calendrier d'EDF
 * pour l'EJP. 0 pour une offre qui ne lit aucun calendrier.
 */
export function offerUncoloredDays(offer: ColorDependentOffer, counts: { tempo: number; season: number; ejp: number }): number {
  if (offer.offerType === 'TEMPO') return counts.tempo
  if (offer.offerType === 'EJP') return offer.ejp_normal && offer.ejp_peak ? counts.ejp : 0
  if (offer.offerType === 'SEASONAL' && offer.hc_price_winter && offer.hp_price_winter && (offer.peak_day_price ?? 0) > 0) {
    return counts.season
  }
  return 0
}
