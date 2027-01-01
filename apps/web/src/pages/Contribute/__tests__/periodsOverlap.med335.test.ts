import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { periodsOverlap } from '../utils/offerPricing'

describe.each(['Europe/Paris', 'UTC', 'America/New_York'])('MED-335, chevauchement depuis %s', zone => {
  beforeEach(() => { vi.stubEnv('TZ', zone) })
  afterEach(() => { vi.unstubAllEnvs() })

  it('sépare deux grilles distantes d’une seconde', () => {
    expect(periodsOverlap('2026-07-31T22:00:00Z', '2026-09-14T21:59:59Z', '2026-09-14T22:00:00Z')).toBe(false)
  })

  it('sépare deux jours consécutifs', () => {
    expect(periodsOverlap('2026-03-16', '2026-07-31', '2026-08-01')).toBe(false)
  })

  it('détecte un chevauchement réel', () => {
    expect(periodsOverlap('2026-07-31T22:00:00Z', '2026-09-14T22:00:01Z', '2026-09-14T22:00:00Z')).toBe(true)
  })
})
