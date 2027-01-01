import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import type { EnergyOffer } from '@/api/energy'
import { dayBefore, findLaterOpenGrid, findOpenGridToClose } from '../utils/gridReplacement'

const grille: EnergyOffer = {
  id: 'flex6', provider_id: 'edf', name: 'Flex', offer_type: 'BASE', power_kva: 6,
  subscription_price: 16, base_price: 0.25, valid_from: '2026-07-31T22:00:00+00:00',
}

describe.each(['Europe/Paris', 'UTC', 'America/New_York'])('MED-335, remplacement depuis %s', zone => {
  beforeEach(() => { vi.stubEnv('TZ', zone) })
  afterEach(() => { vi.unstubAllEnvs() })

  // EDF Flex (#301), la grille du 15 septembre clôt la précédente le 14.
  it.each([
    ['2026-09-14T22:00:00+00:00', '2026-09-14'],
    ['2026-08-31T22:00:00+00:00', '2026-08-31'],
    ['2026-09-15', '2026-09-14'],
    ['2026-12-31T23:00:00Z', '2026-12-31'],
    ['2026-02-28T23:00:00Z', '2026-02-28'],
    ['2024-03-01', '2024-02-29'],
  ])('calcule la veille de %s à Paris', (début, veille) => {
    expect(dayBefore(début)).toBe(veille)
  })

  it('ne clôt rien le jour même', () => {
    expect(findOpenGridToClose([grille], 'Flex', '2026-08-01')).toEqual([])
  })

  it('ne voit aucune grille postérieure le jour même', () => {
    expect(findLaterOpenGrid([grille], 'Flex', '2026-08-01')).toBeUndefined()
  })

  it('clôt la grille pour un import du lendemain', () => {
    expect(findOpenGridToClose([grille], 'Flex', '2026-08-02')).toEqual([grille])
  })

  it('repère la grille postérieure pour un import de la veille', () => {
    expect(findLaterOpenGrid([grille], 'Flex', '2026-07-31')).toEqual(grille)
  })
})
