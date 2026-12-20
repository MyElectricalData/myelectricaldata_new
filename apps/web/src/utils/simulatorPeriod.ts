/** Premier et dernier jours couverts par les relevés en cache, bornes incluses. */
export interface CacheDayRange {
  first: string
  last: string
}

/** Extrait les dix premiers caractères de chaque date et renvoie les jours extrêmes, ou null sans relevé. */
export function cacheDayRange(_readings: Iterable<{ date: string }>): CacheDayRange | null {
  throw new Error('MED-264 : a implementer')
}

/** Énumère les années civiles de la plage de la plus récente à la plus ancienne, ou renvoie une liste vide sans plage. */
export function availableSimulationYears(_range: CacheDayRange | null): number[] {
  throw new Error('MED-264 : a implementer')
}

/**
 * Couvre du 1er janvier au 31 décembre, ou jusqu'à la veille de today en UTC pour l'année en cours.
 * Le 1er janvier, la fin tombe le 31 décembre précédent et précède donc le début.
 */
export function yearPeriod(_year: number, _today: string): { start: string; end: string } {
  throw new Error('MED-264 : a implementer')
}

/** Période initiale et indicateur de repli sur les derniers jours du cache. */
export interface InitialPeriod {
  start: string
  end: string
  fallback: boolean
}

/**
 * Conserve la préférence si le cache est absent ou si au moins un jour est commun, bornes incluses.
 * Sinon, active le repli et couvre les 365 jours se terminant à range.last, sans remonter avant range.first.
 */
export function resolveInitialPeriod(
  _preferred: { start: string; end: string },
  _range: CacheDayRange | null,
): InitialPeriod {
  throw new Error('MED-264 : a implementer')
}

/** Privilégie le début du cache, puis le jour de première disponibilité, puis celui d'activation, ou renvoie undefined. */
export function simulationMinDate(
  _range: CacheDayRange | null,
  _oldestAvailableDate?: string | null,
  _activationDate?: string | null,
): string | undefined {
  throw new Error('MED-264 : a implementer')
}
