import { describe, expect, it } from 'vitest'
import type { TempoDay, TempoForecastDay } from '@/api/tempo'
import { applyPublishedColors } from '@/utils/tempoForecast'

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
