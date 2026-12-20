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
  _results: T[],
): { ranked: T[]; unpriceable: T[] } {
  throw new Error('MED-264 : a implementer')
}

/** Renvoie la première et la dernière offre classées et la différence de leurs coûts, ou null si le classement est vide. */
export function rankingSummary<T extends RankableResult>(
  _ranked: T[],
): { best: T; worst: T; savings: number } | null {
  throw new Error('MED-264 : a implementer')
}
