import { describe, expect, it } from 'vitest'
import type { TempoAccuracyReport, TempoAccuracyRow, TempoDay, TempoForecastDay } from '@/api/tempo'
import { applyPublishedColors, measuredAccuracy } from '@/utils/tempoForecast'

const prevision: TempoForecastDay = {
  date: '2026-12-14', day_in_season: 105,
  probability_blue: 95, probability_white: 3.25, probability_red: 1.75,
  most_likely: 'BLUE', confidence: 'medium', threshold_white_red: 1,
  threshold_red: 2, normalized_consumption: -1, forecast_type: 'D-1',
  factors: { is_winter: true, is_weekend: false, days_remaining_in_season: 260,
    blue_remaining: 200, white_remaining: 40, red_remaining: 20, has_rte_data: true },
}

describe('applyPublishedColors', () => {
  // Chaque couleur publiée remplace les probabilités et la provenance de la prévision.
  it.each(['BLUE', 'WHITE', 'RED'] as const)('applique la couleur publiée %s', (color) => {
    const jours: TempoDay[] = [{ date: '2026-12-14', color }]
    const resultat = applyPublishedColors([prevision], jours)
    expect(resultat[0]).toEqual({ ...prevision,
      probability_blue: color === 'BLUE' ? 100 : 0,
      probability_white: color === 'WHITE' ? 100 : 0,
      probability_red: color === 'RED' ? 100 : 0,
      most_likely: color, confidence: 'high', forecast_type: 'RTE_PUBLISHED',
    })
  })

  // Un jour non publié reste inchangé et les entrées ne sont pas modifiées.
  it('conserve les autres jours sans muter les entrées', () => {
    const previsions = [structuredClone(prevision), { ...structuredClone(prevision), date: '2026-12-15' }]
    const jours: TempoDay[] = [{ date: '2026-12-14', color: 'WHITE' }]
    const avant = structuredClone({ previsions, jours })
    const resultat = applyPublishedColors(previsions, jours)
    expect(resultat[1]).toEqual(avant.previsions[1])
    expect({ previsions, jours }).toEqual(avant)
  })
})

describe('measuredAccuracy (MED-238)', () => {
  const ligne = (horizon: number, n: number, accuracy: number, model_version = '2.42.0'): TempoAccuracyRow => ({
    model_version, horizon, n, accuracy, brier: 1 - accuracy, reliable: n >= 30,
    first_target: '2026-12-01', last_target: '2027-01-10',
  })
  const rapport = (rows: TempoAccuracyRow[], winter_rows: TempoAccuracyRow[] = []): TempoAccuracyReport => ({
    min_samples: 30, current_model_version: '2.42.0', rows, winter_rows,
  })

  // Sous le seuil de n au lendemain : rien de mesuré, la page garde la borne haute du rejeu.
  it('rend null sous le seuil ou sans rapport', () => {
    expect(measuredAccuracy(null)).toBeNull()
    expect(measuredAccuracy(rapport([ligne(1, 29, 0.9), ligne(2, 100, 0.8)]))).toBeNull()
  })

  // Les mesures d'une ancienne version ne comptent pas pour le modèle courant.
  it('ignore les autres versions du modèle', () => {
    expect(measuredAccuracy(rapport([ligne(1, 50, 0.9, '2.41.0'), ligne(1, 10, 0.5)]))).toBeNull()
  })

  // J+2 à J+6 : moyenne pondérée par n ; hiver séparé, chacun soumis au seuil.
  it('agrège le lendemain, J+2..6 et l hiver', () => {
    const resultat = measuredAccuracy(rapport(
      [ligne(1, 40, 0.9), ligne(2, 30, 0.8), ligne(3, 10, 0.6)],
      [ligne(1, 12, 0.75)],
    ))
    expect(resultat?.nextDay).toEqual({ n: 40, accuracy: 0.9, brier: expect.closeTo(0.1) })
    expect(resultat?.later?.n).toBe(40)
    expect(resultat?.later?.accuracy).toBeCloseTo(0.75)
    expect(resultat?.winterNextDay).toBeNull()
  })
})
