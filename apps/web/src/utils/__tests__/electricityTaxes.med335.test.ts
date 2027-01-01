import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { offerPriceMonth } from '../electricityTaxes'

describe.each(['Europe/Paris', 'UTC', 'America/New_York'])('MED-335, %s', zone => {
  beforeEach(() => {
    vi.stubEnv('TZ', zone)
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

  it.each([
    ['début en été', { valid_from: '2026-07-31T22:00:00+00:00' }, '2026-08'],
    ['début en hiver', { valid_from: '2026-01-31T23:00:00Z' }, '2026-02'],
    ['date seule', { valid_from: '2026-08-01' }, '2026-08'],
    ['mise à jour sans début', { price_updated_at: '2026-07-31T22:30:00Z' }, '2026-08'],
    ['offre vide', {}, undefined],
    ['date illisible', { valid_from: 'illisible' }, undefined],
  ] as const)('mois des prix, %s', (_, offre, mois) => {
    expect(offerPriceMonth(offre)).toBe(mois)
  })
})
