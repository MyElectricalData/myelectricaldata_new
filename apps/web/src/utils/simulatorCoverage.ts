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
  const toleratedTrailingDays = missingTrailingDays <= tolerance ? missingTrailingDays : 0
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
