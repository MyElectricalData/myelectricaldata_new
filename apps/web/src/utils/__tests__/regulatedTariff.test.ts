import { describe, expect, it } from 'vitest'
import type { EnergyOffer } from '@/api/energy'

interface Tarifs {
  isRegulatedOffer(offer: EnergyOffer | null, providerName?: string | null): boolean
  regulatedGrids(offer: EnergyOffer, offers: EnergyOffer[]): EnergyOffer[]
  gridForDay(grids: EnergyOffer[], day: string): EnergyOffer | null
}

// Le module peut manquer en phase rouge sans empêcher la collecte des autres tests.
const modules = import.meta.glob<Tarifs>('../regulatedTariff.ts', { eager: true })
function tarifs() {
  const module = modules['../regulatedTariff.ts']
  expect(module, 'Le module regulatedTariff doit exister').toBeDefined()
  return module
}

const base: EnergyOffer = {
  id: 'base', provider_id: 'p1', name: 'Tarif Bleu', offer_type: 'BASE', power_kva: 6,
  base_price: 0.1952, subscription_price: 15.47, is_active: true,
}
const double = { ...base, offer_type: 'HC_HP', hc_price: 0.1, hp_price: 0.2 }
const tempo = {
  ...base, offer_type: 'TEMPO', tempo_blue_hc: 0.1, tempo_blue_hp: 0.2,
  tempo_white_hc: 0.3, tempo_white_hp: 0.4, tempo_red_hc: 0.5, tempo_red_hp: 0.6,
}

describe('Reconnaissance des offres réglementées', () => {
  it.each([
    ['EDF Base', base, 'EDF', true],
    ['EDF heures creuses', double, 'EDF', true],
    ['EDF Tempo renommée', { ...tempo, name: 'Tempo' }, 'EDF', true],
    ['autre fournisseur', base, 'Autre', false],
    ['offre de marché', { ...base, name: 'Zen Fixe' }, 'EDF', false],
    ['option EJP', { ...base, offer_type: 'EJP' }, 'EDF', false],
    ['offre absente', null, 'EDF', false],
    ['fournisseur absent', base, undefined, false],
    ['fournisseur inconnu', base, null, false],
  ] as const)('%s', (_, offer, provider, expected) => {
    expect(tarifs().isRegulatedOffer(offer, provider)).toBe(expected)
  })
})

describe('Constitution de la chaîne de grilles', () => {
  it.each([base, double])('isole le Tarif Bleu de même fournisseur, puissance et type ($offer_type)', (offer) => {
    const closed = { ...offer, id: 'close', is_active: false, valid_to: '2026-07-31T21:59:59Z' }
    const others = [
      { ...offer, id: 'marché', name: 'Zen Fixe' }, { ...offer, id: 'autre', provider_id: 'p2' },
      { ...offer, id: 'puissance', power_kva: 9 }, { ...offer, id: 'inactive', is_active: false },
      { ...tempo, id: 'tempo' },
    ]
    expect(tarifs().regulatedGrids(offer, [closed, ...others, offer]).map(g => g.id).sort())
      .toEqual(['base', 'close'])
  })

  it('relie les deux noms successifs de Tempo', () => {
    const next = { ...tempo, id: 'nouvelle', name: 'Tempo' }
    expect(tarifs().regulatedGrids(next, [tempo, next, base]).map(g => g.id).sort()).toEqual(['base', 'nouvelle'])
  })

  it.each([
    { offer: base, key: 'base_price' }, { offer: double, key: 'hc_price' }, { offer: double, key: 'hp_price' },
    ...Object.keys(tempo).filter(key => key.startsWith('tempo_')).map(key => ({ offer: tempo, key })),
  ])('accepte les décimaux et écarte les prix nuls pour $key', ({ offer, key }) => {
    const candidates = [null, 0, '0.00000', '0.19520'].map(value => ({
      ...offer, id: String(value), [key]: value,
    }))
    expect(tarifs().regulatedGrids(offer, candidates).map(g => g.id)).toEqual(['0.19520'])
  })

  it('écarte les durées nulles et négatives', () => {
    const start = '2026-08-01T00:00:00Z'
    const candidates = [start, '2026-07-31T12:00:00Z'].map(valid_to => ({ ...base, valid_from: start, valid_to }))
    expect(tarifs().regulatedGrids(base, candidates)).toEqual([])
  })
})

describe('Grille en vigueur à midi à Paris', () => {
  it.each([
    ['2026-07-31', '2026-08-01', '2026-07-31T21:59:59+00:00', '2026-07-31T22:00:00+00:00'],
    ['2026-01-31', '2026-02-01', '2026-01-31T22:59:59Z', '2026-01-31T23:00:00Z'],
  ])('inclut le dernier jour %s et le premier jour %s', (last, first, end, start) => {
    const old = { ...base, valid_to: end }
    const next = { ...base, id: 'nouvelle', valid_from: start }
    expect(tarifs().gridForDay([old, next], last)).toEqual(old)
    expect(tarifs().gridForDay([old, next], first)).toEqual(next)
  })

  it.each([
    ['2026-03-29', '2026-03-29T10:00:00Z', '2026-03-29T10:00:01Z'],
    ['2026-10-25', '2026-10-25T11:00:00Z', '2026-10-25T11:00:01Z'],
  ])('départage les chevauchements à midi précis le %s', (day, noon, later) => {
    const winner = { ...base, id: 'midi', valid_from: noon }
    const grids = [winner, { ...base, valid_from: later }, base, { ...base, valid_from: '2025-01-01' }]
    expect(tarifs().gridForDay(grids, day)).toEqual(winner)
  })

  it('à début égal, garde la grille qui finit le plus tard, quel que soit l’ordre', () => {
    const closed = { ...base, id: 'republiée', valid_from: '2026-08-01', valid_to: '2026-08-20' }
    const open = { ...base, id: 'ouverte', valid_from: '2026-08-01' }
    for (const grids of [[closed, open], [open, closed]]) {
      expect(tarifs().gridForDay(grids, '2026-08-10')).toEqual(open)
    }
  })

  it('renvoie null entre deux grilles', () => {
    expect(tarifs().gridForDay([
      { ...base, valid_to: '2026-07-01' }, { ...base, valid_from: '2026-08-01' },
    ], '2026-07-15')).toBeNull()
  })
})
