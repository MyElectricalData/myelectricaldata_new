/**
 * Couverture des données d'une simulation (MED-255, issue #279).
 *
 * Le simulateur calcule sur les seuls jours présents en cache : une plage demandée
 * (année glissante, année Tempo, année civile) dont une partie n'a aucune donnée
 * produit un résultat sur moins de jours que prévu. Cet utilitaire compare la plage
 * demandée aux jours réellement couverts pour pouvoir le signaler.
 */

/**
 * Jours de fin de plage tolérés sans alerte : les relevés Enedis arrivent à J-1 ou
 * plus tard (marge J-3 côté client, MED-191). Sans tolérance, toute simulation qui
 * finit à J-1 serait signalée partielle.
 */
export const COVERAGE_TRAILING_TOLERANCE_DAYS = 3

const DAY_MS = 24 * 60 * 60 * 1000

export interface SimulatorCoverage {
  requestedStart: string
  requestedEnd: string
  /** Nombre de jours de la plage demandée, bornes incluses */
  requestedDays: number
  /** Jours de la plage qui ont au moins un relevé */
  coveredDays: number
  firstCoveredDay: string | null
  lastCoveredDay: string | null
  /** Jours sans donnée avant le premier jour couvert (toute la plage si aucun) */
  missingLeadingDays: number
  /** Jours sans donnée entre le premier et le dernier jour couverts */
  missingGapDays: number
  /** Jours sans donnée après le dernier jour couvert */
  missingTrailingDays: number
  /** Part des jours de fin manquants tolérée (tous ou aucun) */
  toleratedTrailingDays: number
  /** Jours manquants signalés (début + trous + fin non tolérée) */
  missingDays: number
  /** Jours manquants antérieurs à la première date disponible chez Enedis */
  missingBeforeOldestAvailable: number
  isPartial: boolean
}

export interface SimulatorCoverageOptions {
  trailingToleranceDays?: number
  oldestAvailableDate?: string | null
  /**
   * Jour courant (YYYY-MM-DD). Fourni, la tolérance ne vaut que si la FIN de la
   * plage demandée est récente (au plus 2 x `trailingToleranceDays` jours avant lui :
   * la tolérance, plus le décalage des périodes glissantes qui finissent à J-2) :
   * sur une période ancienne, le retard de livraison Enedis est écoulé et la fin
   * manquante est signalée. Omis, la tolérance s'applique quelle que soit la date.
   */
  today?: string
}

/** Jour courant local (YYYY-MM-DD), pour l'option `today`. */
export function localToday(now: Date = new Date()): string {
  const pad = (value: number) => String(value).padStart(2, '0')
  return `${now.getFullYear()}-${pad(now.getMonth() + 1)}-${pad(now.getDate())}`
}

/** Jour (YYYY-MM-DD) de chaque relevé : un point est horodaté au début de son intervalle. */
export function coveredDaysFromReadings(readings: Iterable<{ date: string }>): Set<string> {
  const days = new Set<string>()
  for (const reading of readings) {
    if (reading?.date) days.add(reading.date.slice(0, 10))
  }
  return days
}

const dayIndex = (day: string): number => Math.round(Date.parse(day + 'T00:00:00Z') / DAY_MS)

const dayFromIndex = (index: number): string => new Date(index * DAY_MS).toISOString().slice(0, 10)

export function computeSimulatorCoverage(
  requestedStart: string,
  requestedEnd: string,
  coveredDays: Iterable<string>,
  options: SimulatorCoverageOptions = {},
): SimulatorCoverage {
  const tolerance = options.trailingToleranceDays ?? COVERAGE_TRAILING_TOLERANCE_DAYS
  const startIndex = dayIndex(requestedStart)
  const endIndex = dayIndex(requestedEnd)
  const requestedDays = Math.max(0, endIndex - startIndex + 1)

  const covered = new Set<number>()
  for (const day of coveredDays) {
    const index = dayIndex(day.slice(0, 10))
    if (index >= startIndex && index <= endIndex) covered.add(index)
  }

  let first: number | null = null
  let last: number | null = null
  for (const index of covered) {
    if (first === null || index < first) first = index
    if (last === null || index > last) last = index
  }

  const missingLeadingDays = first === null ? requestedDays : first - startIndex
  const missingTrailingDays = last === null ? 0 : endIndex - last
  const missingGapDays = first === null || last === null ? 0 : last - first + 1 - covered.size
  const trailingIsRecent = !options.today || endIndex >= dayIndex(options.today) - 2 * tolerance
  const toleratedTrailingDays = missingTrailingDays <= tolerance && trailingIsRecent ? missingTrailingDays : 0
  const missingDays = missingLeadingDays + missingGapDays + missingTrailingDays - toleratedTrailingDays

  let missingBeforeOldestAvailable = 0
  if (options.oldestAvailableDate) {
    const limit = Math.min(dayIndex(options.oldestAvailableDate.slice(0, 10)), endIndex + 1)
    for (let index = startIndex; index < limit; index++) {
      if (!covered.has(index)) missingBeforeOldestAvailable++
    }
  }

  return {
    requestedStart,
    requestedEnd,
    requestedDays,
    coveredDays: covered.size,
    firstCoveredDay: first === null ? null : dayFromIndex(first),
    lastCoveredDay: last === null ? null : dayFromIndex(last),
    missingLeadingDays,
    missingGapDays,
    missingTrailingDays,
    toleratedTrailingDays,
    missingDays,
    missingBeforeOldestAvailable,
    isPartial: missingDays > 0,
  }
}

/** Jour YYYY-MM-DD en toutes lettres (« 1 août 2026 »), sans décalage de fuseau. */
export function formatCoverageDay(day: string): string {
  return new Date(day + 'T00:00:00Z').toLocaleDateString('fr-FR', {
    day: 'numeric',
    month: 'long',
    year: 'numeric',
    timeZone: 'UTC',
  })
}

const plural = (count: number, word: string): string => `${count} ${word}${count > 1 ? 's' : ''}`

/**
 * Phrases de l'avertissement de couverture partielle, communes au bandeau et au PDF.
 * `null` quand la plage est couverte (à la tolérance de fin près).
 */
export function describeSimulatorCoverage(coverage: SimulatorCoverage, oldestAvailableDate?: string | null): string[] | null {
  if (!coverage.isPartial) return null
  const lines: string[] = []
  if (coverage.firstCoveredDay && coverage.lastCoveredDay) {
    lines.push(
      `Seuls ${plural(coverage.coveredDays, 'jour')} sur ${coverage.requestedDays} ont des données : ` +
        `la simulation couvre du ${formatCoverageDay(coverage.firstCoveredDay)} au ${formatCoverageDay(coverage.lastCoveredDay)}, ` +
        `pas toute la période demandée (${formatCoverageDay(coverage.requestedStart)} au ${formatCoverageDay(coverage.requestedEnd)}).`,
    )
  }
  const parts: string[] = []
  if (coverage.missingLeadingDays > 0) parts.push(`${plural(coverage.missingLeadingDays, 'jour')} en début de période`)
  if (coverage.missingGapDays > 0) parts.push(`${plural(coverage.missingGapDays, 'jour')} sans mesure en cours de période`)
  const trailing = coverage.missingTrailingDays - coverage.toleratedTrailingDays
  if (trailing > 0) parts.push(`${plural(trailing, 'jour')} en fin de période`)
  lines.push(`${plural(coverage.missingDays, 'jour')} manquant${coverage.missingDays > 1 ? 's' : ''} (${parts.join(', ')}) : les coûts sont calculés sans eux.`)
  if (coverage.missingBeforeOldestAvailable > 0 && oldestAvailableDate) {
    lines.push(
      `Enedis ne fournit pas de données avant le ${formatCoverageDay(oldestAvailableDate.slice(0, 10))} ` +
        `(${plural(coverage.missingBeforeOldestAvailable, 'jour')} de la période ne pourront pas être récupérés).`,
    )
  }
  return lines
}
