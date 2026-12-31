/**
 * Relevés de consommation du simulateur, convertis en énergie par demi-heure (MED-268, extrait de Simulator.tsx).
 */
import type { EnedisMeasure } from '@/types/api'
import { dedupeReadings, getIntervalLength, getReadings, getUnit, hasReadings, readingEnergyWh, readingHours } from '@/utils/enedisMeasure'

export interface ConsumptionPoint {
  /** Horodatage Enedis tel que reçu (heure locale naïve, début d'intervalle) */
  date: string
  /** Jour civil YYYY-MM-DD */
  dateOnly: string
  /** Énergie du relevé en Wh */
  value: number
  /** Heure locale 0-23 lue dans l'horodatage */
  hour: number
  /** Minute de début lue dans l'horodatage */
  minute: number
  /** Durée du relevé en minutes, d'après son propre pas */
  durationMinutes: number
}

/**
 * Points de consommation (Wh) des mesures, dans l'ordre d'arrivée, doublons retirés : une date n'est gardée
 * qu'une fois, sauf l'heure répétée du passage à l'heure d'hiver, gardée deux fois (50 demi-heures ce jour-là,
 * l'ancienne déduplication sur la seule date jetait la 2e occurrence).
 *
 * Attend des mesures DÉJÀ fusionnées en un seul lot (le simulateur passe la seule mesure du cache) : la
 * déduplication porte sur leur concaténation. Deux lots qui se recouvrent se fusionnent d'abord par
 * `mergeMeasures` (le lot qui porte le plus d'occurrences gagne), sinon l'occurrence d'été de l'un et
 * celle de l'autre compteraient comme été + hiver.
 */
export function consumptionPointsFromMeasures(measures: EnedisMeasure[]): ConsumptionPoint[] {
  const points: ConsumptionPoint[] = []
  for (const measure of measures) {
    if (!hasReadings(measure)) continue
    const unit = getUnit(measure) || 'W'
    const intervalLength = getIntervalLength(measure)
    for (const reading of getReadings(measure)) {
      // Valeur numérique : 0 reste une lecture valide (la chaîne "0" l'était en v5)
      if (Number.isNaN(reading.value) || !reading.date) continue
      // « 2024-10-04T01:00:00 » ou « 2024-10-04 01:00:00 »
      const [dateOnly, timePart] = reading.date.split(/[ T]/)
      const [hour, minute] = (timePart ?? '').split(':')
      points.push({
        date: reading.date,
        dateOnly,
        // Énergie du relevé (Wh) : puissance × SON pas, sinon celui de la mesure, sinon 30 min (MED-24)
        value: readingEnergyWh(reading, unit, intervalLength),
        hour: parseInt(hour) || 0,
        minute: parseInt(minute) || 0,
        durationMinutes: Math.round(readingHours(reading, intervalLength) * 60),
      })
    }
  }
  return dedupeReadings(points)
}
