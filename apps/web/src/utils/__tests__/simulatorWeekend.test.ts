import { afterAll, beforeAll, describe, expect, it } from 'vitest'
import { buildMeasure } from '../enedisMeasure'
import { offpeakConfigResolver } from '../offpeakHours'
import { consumptionPointsFromMeasures } from '../simulatorReadings'
import { computeWeekendCost } from '../simulatorWeekend'

declare const process: { env: { TZ?: string } }

const compteur = { ranges: ['22:00-06:00'] }
const compteurMidi = { ranges: ['01:00-07:00', '12:00-14:00'] }
const commun = { id: 'offre', provider_id: 'p', subscription_price: 0 }
const prixBase = { base_price: 0.2, base_price_weekend: 0.1 }
const prixHc = { hc_price: 0.1, hp_price: 0.3, hc_price_weekend: 0.05, hp_price_weekend: 0.05 }
const edfBase = { ...commun, ...prixBase, providerName: 'EDF', name: 'Zen Week-End', offer_type: 'BASE_WEEKEND' } as const
const engie = { ...edfBase, providerName: 'Engie', name: 'Happy Week-end' } as const
const edfHc = { ...commun, ...prixHc, providerName: 'EDF', name: 'Zen Week-End Plus', offer_type: 'HC_WEEKEND' } as const
const enercoop = { ...edfHc, providerName: 'Enercoop', name: 'FlexiWatt Nuit & Week-end', offer_type: 'HC_NUIT_WEEKEND' } as const
const ohm = { ...enercoop, providerName: 'OHM', name: 'Week-end' } as const
const alternaBase = { ...edfBase, providerName: 'Alterna', name: 'Base week-end' } as const
const alternaHc = { ...edfHc, providerName: 'Alterna', name: 'HC week-end' } as const
const alternaNuit = { ...enercoop, providerName: 'Alterna', name: 'Nuit et week-end' } as const
const historique = { ...enercoop, offer_type: 'WEEKEND' } as const

function heures(jour: string, ...horaires: string[]) {
  return horaires.map(horaire => `${jour}T${horaire}:00`)
}

const semaine = [
  ...heures('2026-07-10', '12:00', '22:00', '23:00'), ...heures('2026-07-11', '00:00', '12:00'),
  ...heures('2026-07-12', '23:00'), ...heures('2026-07-13', '00:00', '06:00'),
  ...heures('2026-07-14', '12:00'), ...heures('2026-07-15', '05:00', '22:00'),
]

const tarifsSemaine = [
  [edfBase, 18, 18], [engie, 18, 18], [alternaBase, 19, 19],
  [edfHc, 13, 17], [alternaHc, 15.5, 17.5], [enercoop, 17, 17],
  [ohm, 15.5, 17.5], [alternaNuit, 19.5, 19.5], [historique, 19.5, 19.5],
] as const

function points(dates: string[], value = 10000) {
  return consumptionPointsFromMeasures([buildMeasure(dates.map(date => ({ date, value })), {
    grandeurMetier: 'CONS', unite: 'Wh', pas: 'PT30M',
  })])
}

type Offre = Parameters<typeof computeWeekendCost>[1] & { providerName: string | null | undefined }

function calcul(offre: Offre, releves: ReturnType<typeof points>, config = compteur) {
  return computeWeekendCost(releves, offre, {
    providerName: offre.providerName, offpeakConfigAt: offpeakConfigResolver(config),
  })
}

function bilan(offre: Offre, dates = semaine, config = compteur) {
  return calcul(offre, points(dates), config)
}

it.each(tarifsSemaine)('$providerName, $offer_type sur les deux compteurs', (offre, nuit, midi) => {
  expect.soft(bilan(offre).energyCost, 'compteur de nuit').toBeCloseTo(nuit)
  expect(bilan(offre, semaine, compteurMidi).energyCost, 'compteur avec plage à midi').toBeCloseTo(midi)
})

describe('Jour civil de Paris depuis New York', () => {
  let originalTZ: string | undefined
  beforeAll(() => {
    originalTZ = process.env.TZ
    process.env.TZ = 'America/New_York'
  })
  afterAll(() => {
    if (originalTZ === undefined) delete process.env.TZ
    else process.env.TZ = originalTZ
  })

  it.each([
    ['2026-07-11T00:30:00+02:00', 1, 0.5], ['2026-07-13T00:30:00+02:00', 2, 1],
    ['2026-07-14T00:30:00+02:00', 1, 0.5], ['2026-07-15T00:30:00+02:00', 2, 1],
  ] as const)('facture le relevé du %s au tarif parisien', (date, base, nuit) => {
    expect.soft(bilan(edfBase, [date]).energyCost).toBeCloseTo(base)
    expect(bilan(enercoop, [date]).energyCost).toBeCloseTo(nuit)
  })
})

it.each([
  [{ ...edfBase, base_price: '0.20000', base_price_weekend: '0.10000' }, 18],
  [{ ...enercoop, hc_price: '0.10000', hp_price: '0.30000', hc_price_weekend: '0.05000', hp_price_weekend: '0.05000' }, 17],
] as const)('accepte les prix de $providerName en chaînes', (offre, euros) => {
  expect(bilan(offre).energyCost).toBeCloseTo(euros)
})

const annee = points(Array.from({ length: 8760 }, (_, heure) =>
  new Date(Date.UTC(2025, 0, 1, heure)).toISOString().slice(0, 19)), 1000)
const zero = { baseWeekendKwh: 0, baseWeekdayKwh: 0, hcWeekendKwh: 0, hcKwh: 0, hpKwh: 0 }

it.each([
  [edfBase, { baseWeekendKwh: 2736, baseWeekdayKwh: 6024 }, 1478.40],
  [engie, { baseWeekendKwh: 2736, baseWeekdayKwh: 6024 }, 1478.40],
  [alternaBase, { baseWeekendKwh: 2496, baseWeekdayKwh: 6264 }, 1502.40],
  [edfHc, { hcWeekendKwh: 2736, hcKwh: 2008, hpKwh: 4016 }, 1542.40],
  [alternaHc, { hcWeekendKwh: 2496, hcKwh: 2088, hpKwh: 4176 }, 1586.40],
  [enercoop, { hcWeekendKwh: 2736, hcKwh: 1757, hpKwh: 4267 }, 1592.60],
  [ohm, { hcWeekendKwh: 2496, hcKwh: 2088, hpKwh: 4176 }, 1586.40],
  [alternaNuit, { hcWeekendKwh: 2496, hcKwh: 1827, hpKwh: 4437 }, 1638.60],
] as const)('$providerName, $offer_type retrouve le bilan annuel de 2025', (offre, attendu, euros) => {
  expect(annee).toHaveLength(8760)
  const resultat = calcul(offre, annee)
  expect.soft(resultat).toMatchObject({ ...zero, ...attendu })
  expect(resultat.energyCost).toBeCloseTo(euros, 6)
})

it('compte le samedi en base ordinaire sans prix de base réduit', () => {
  const resultat = bilan({ ...edfBase, base_price_weekend: null }, heures('2026-07-11', '12:00'))
  expect(resultat).toEqual({ ...zero, baseWeekdayKwh: 10, energyCost: 2 })
})

it.each([edfHc, enercoop, ohm])('$providerName applique le prix creux ordinaire sans prix de week-end', offre => {
  const resultat = bilan({ ...offre, hc_price_weekend: null, hp_price_weekend: null }, heures('2026-07-11', '12:00'))
  expect(resultat.energyCost).toBeCloseTo(1)
})

// Graphies de l'import du dépôt (import_github_offers.py) et du formulaire de contribution
it.each(['OHM', ' ohm ', 'Ohm Énergie', 'OHM Energie'])('reconnaît OHM sous le nom « %s »', providerName => {
  expect(bilan({ ...ohm, providerName }, semaine, compteurMidi).energyCost).toBeCloseTo(17.5)
})

it.each(['Énergie', 'Ohmega', 'La Belle Énergie'])('ne confond pas « %s » avec un fournisseur connu', providerName => {
  expect(bilan({ ...enercoop, providerName }).energyCost).toBeCloseTo(19.5)
})

it.each([null, undefined])('applique la règle historique avec un fournisseur %s', providerName => {
  expect(bilan({ ...enercoop, providerName }).energyCost).toBeCloseTo(19.5)
})

it.each([edfBase, edfHc, enercoop, ohm, historique])('$providerName, $offer_type accepte les relevés en ordre inverse', offre => {
  const releves = points(semaine)
  expect(calcul(offre, [...releves].reverse())).toEqual(calcul(offre, releves))
})

it.each([edfBase, edfHc, enercoop, historique])('$offer_type donne un bilan nul sans relevé', offre => {
  expect(calcul(offre, [])).toEqual({ ...zero, energyCost: 0 })
})
