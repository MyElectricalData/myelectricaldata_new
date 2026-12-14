import type { TempoAccuracyReport, TempoAccuracyRow, TempoDay, TempoForecastDay } from '@/api/tempo'

/** Provenance d'un jour dont la couleur est déjà publiée par RTE (MED-235, #278). */
export const RTE_PUBLISHED = 'RTE_PUBLISHED'

/**
 * Recouvre les prévisions par les couleurs réelles déjà connues du calendrier Tempo.
 *
 * RTE publie la couleur de J+1 vers 11 h : dès qu'elle est dans le calendrier, la page l'affiche
 * à 100 % au lieu de la prévision, y compris en mode client où la prévision vient de la passerelle.
 * Les entrées ne sont pas modifiées.
 */
export function applyPublishedColors(forecasts: TempoForecastDay[], days: TempoDay[]): TempoForecastDay[] {
  const published = new Map(days.map((day) => [day.date, day.color]))
  return forecasts.map((forecast) => {
    const color = published.get(forecast.date)
    if (!color) return forecast
    return {
      ...forecast,
      probability_blue: color === 'BLUE' ? 100 : 0,
      probability_white: color === 'WHITE' ? 100 : 0,
      probability_red: color === 'RED' ? 100 : 0,
      most_likely: color,
      confidence: 'high',
      forecast_type: RTE_PUBLISHED,
    }
  })
}

/** Justesse agrégée sur un groupe d'horizons (moyennes pondérées par le nombre de prévisions). */
export interface MeasuredAccuracy {
  n: number
  accuracy: number
  brier: number
}

function aggregate(rows: TempoAccuracyRow[]): MeasuredAccuracy | null {
  const n = rows.reduce((total, row) => total + row.n, 0)
  if (!n) return null
  return {
    n,
    accuracy: rows.reduce((total, row) => total + row.accuracy * row.n, 0) / n,
    brier: rows.reduce((total, row) => total + row.brier * row.n, 0) / n,
  }
}

/**
 * Justesse réellement mesurée de la version courante du modèle (MED-238), pour le lendemain (J+1)
 * et pour J+2 à J+6, sur l'année et en hiver. `nextDay` vaut null tant que le lendemain n'a pas
 * atteint `min_samples` prévisions comparées : la page garde alors son texte de borne haute.
 */
export function measuredAccuracy(report: TempoAccuracyReport | undefined | null): {
  nextDay: MeasuredAccuracy
  later: MeasuredAccuracy | null
  winterNextDay: MeasuredAccuracy | null
} | null {
  if (!report) return null
  const current = (rows: TempoAccuracyRow[]) =>
    rows.filter((row) => row.model_version === report.current_model_version)
  const rows = current(report.rows)
  const nextDay = aggregate(rows.filter((row) => row.horizon === 1))
  if (!nextDay || nextDay.n < report.min_samples) return null
  const later = aggregate(rows.filter((row) => row.horizon > 1))
  const winterNextDay = aggregate(current(report.winter_rows ?? []).filter((row) => row.horizon === 1))
  return {
    nextDay,
    later: later && later.n >= report.min_samples ? later : null,
    winterNextDay: winterNextDay && winterNextDay.n >= report.min_samples ? winterNextDay : null,
  }
}
