/**
 * Périodes du simulateur sur un historique long (MED-264, issue #286).
 *
 * Le calcul ne lit que les relevés du cache : la plage du cache dit exactement ce qui est
 * chiffrable, en portail comme en client local. Jours au format YYYY-MM-DD, calculés en UTC.
 */

const DAY_MS = 24 * 60 * 60 * 1000
const dayIndex = (day: string): number => Math.round(Date.parse(day.slice(0, 10) + 'T00:00:00Z') / DAY_MS)
const dayFromIndex = (index: number): string => new Date(index * DAY_MS).toISOString().slice(0, 10)

/** Premier et dernier jours couverts par les relevés en cache, bornes incluses. */
export interface CacheDayRange {
  first: string
  last: string
}

/** Extrait les dix premiers caractères de chaque date et renvoie les jours extrêmes, ou null sans relevé. */
export function cacheDayRange(readings: Iterable<{ date: string }>): CacheDayRange | null {
  let first: string | null = null
  let last: string | null = null
  for (const reading of readings) {
    const day = reading?.date?.slice(0, 10)
    if (!day) continue
    if (first === null || day < first) first = day
    if (last === null || day > last) last = day
  }
  return first !== null && last !== null ? { first, last } : null
}

/**
 * Énumère les années civiles de la plage de la plus récente à la plus ancienne, ou renvoie une liste vide sans plage.
 * Avec `coveredDays` (jours réellement en cache), une année sans aucun relevé (trou de l'historique) est écartée.
 */
export function availableSimulationYears(range: CacheDayRange | null, coveredDays?: ReadonlySet<string>): number[] {
  if (!range) return []
  const yearsWithData = coveredDays ? new Set(Array.from(coveredDays, day => Number(day.slice(0, 4)))) : null
  const years: number[] = []
  for (let year = Number(range.last.slice(0, 4)); year >= Number(range.first.slice(0, 4)); year--) {
    if (!yearsWithData || yearsWithData.has(year)) years.push(year)
  }
  return years
}

/** Vrai si un jour couvert tombe dans la plage (bornes incluses). */
function hasCoveredDay(start: string, end: string, coveredDays: ReadonlySet<string>): boolean {
  for (const day of coveredDays) if (day >= start && day <= end) return true
  return false
}

/**
 * Couvre du 1er janvier au 31 décembre, ou jusqu'à la veille de today en UTC pour l'année en cours.
 * Le 1er janvier, la fin tombe le 31 décembre précédent et précède donc le début.
 */
export function yearPeriod(year: number, today: string): { start: string; end: string } {
  const start = `${year}-01-01`
  if (year !== Number(today.slice(0, 4))) return { start, end: `${year}-12-31` }
  return { start, end: dayFromIndex(dayIndex(today) - 1) }
}

/** Période initiale et indicateur de repli sur les derniers jours du cache. */
export interface InitialPeriod {
  start: string
  end: string
  fallback: boolean
}

/**
 * Conserve la préférence si le cache est absent ou si au moins un jour est commun, bornes incluses
 * (avec `coveredDays`, un jour réellement couvert : un trou de l'historique ne compte pas).
 * Sinon, active le repli et couvre les 365 jours se terminant à range.last, sans remonter avant range.first.
 */
export function resolveInitialPeriod(
  preferred: { start: string; end: string },
  range: CacheDayRange | null,
  coveredDays?: ReadonlySet<string>,
): InitialPeriod {
  const overlaps = range !== null && preferred.start <= range.last && preferred.end >= range.first &&
    (!coveredDays || hasCoveredDay(preferred.start, preferred.end, coveredDays))
  if (!range || overlaps) {
    return { start: preferred.start, end: preferred.end, fallback: false }
  }
  const start = dayFromIndex(Math.max(dayIndex(range.last) - 364, dayIndex(range.first)))
  return { start, end: range.last, fallback: true }
}

/** Privilégie le début du cache, puis le jour de première disponibilité, puis celui d'activation, ou renvoie undefined. */
export function simulationMinDate(
  range: CacheDayRange | null,
  oldestAvailableDate?: string | null,
  activationDate?: string | null,
): string | undefined {
  if (range) return range.first
  if (oldestAvailableDate) return oldestAvailableDate.slice(0, 10)
  if (activationDate) return activationDate.slice(0, 10)
  return undefined
}
