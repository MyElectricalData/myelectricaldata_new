import type { TempoDay, TempoForecastDay } from '@/api/tempo'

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
