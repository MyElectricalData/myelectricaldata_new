import { describe, expect, it } from 'vitest'
import type { OffpeakRange } from '../offpeakHours'

type Offre = { name?: string | null; offer_type?: string | null; providerName?: string | null }
type Regle = {
  kind: 'two_seasons' | 'weekend'
  weekday: 'season' | 'night' | 'meter'
  holidays: boolean
  rangesAt: (day: string) => OffpeakRange[] | null
}

const modules = import.meta.glob<{
  offerOffpeakRule: (offer: Offre | null | undefined) => Regle | null
}>('../offerOffpeak.ts', { eager: true })

function regle(offre: Offre | null | undefined) {
  const calcul = modules['../offerOffpeak.ts']?.offerOffpeakRule
  expect(calcul, 'Export offerOffpeakRule attendu dans utils/offerOffpeak.ts').toBeTypeOf('function')
  return calcul(offre)
}

const plage = (startHour: number, endHour: number) => ({ startHour, startMin: 0, endHour, endMin: 0 })
const entier = [plage(0, 24)]
const hiver = [plage(0, 7), plage(13, 16)]
const ete = [plage(11, 17)]
const nuit = [plage(23, 6)]
const saisons = { name: 'Flexi WATT - 2 saisons', offer_type: 'SEASONAL', providerName: 'Enercoop' }

describe('Flexi WATT - 2 saisons', () => {
  it('impose la grille de saison et les jours fériés', () => {
    expect(regle(saisons)).toMatchObject({ kind: 'two_seasons', weekday: 'season', holidays: true })
  })

  it.each([
    ['2026-01-15', hiver], ['2026-07-16', ete],
    ['2026-03-07', entier], ['2026-03-08', entier],
    ['2026-07-14', entier], ['2026-04-06', entier],
    ['2026-03-31', hiver], ['2026-04-01', ete],
    // Samedi puis Toussaint, entre deux jours ouvrés.
    ['2026-10-30', ete], ['2026-10-31', entier], ['2026-11-01', entier], ['2026-11-02', hiver],
  ] as const)('applique les plages du %s', (jour, attendu) => {
    expect(regle(saisons)?.rangesAt(jour)).toEqual(attendu)
  })
})

describe('Offres de week-end', () => {
  it.each([
    ['Enercoop', 'HC_NUIT_WEEKEND', 'night', true, nuit, entier],
    ['EDF', 'HC_WEEKEND', 'meter', true, null, entier],
    ['OHM', 'HC_NUIT_WEEKEND', 'meter', false, null, null],
    ['Inconnu', 'HC_NUIT_WEEKEND', 'night', false, nuit, nuit],
  ] as const)('%s, %s en semaine, jour férié et week-end', (providerName, offer_type, weekday, holidays, jeudi, ferie) => {
    const offre = regle({ providerName, offer_type })
    expect(offre).toMatchObject({ kind: 'weekend', weekday, holidays })
    expect(offre?.rangesAt('2026-07-16')).toEqual(jeudi)
    expect(offre?.rangesAt('2026-07-14')).toEqual(ferie)
    expect(offre?.rangesAt('2026-07-18')).toEqual(entier)
    expect(offre?.rangesAt('2026-07-19')).toEqual(entier)
  })
})

it.each([
  '2026-03-07', '2026-03-07T02:00:00', '2026-03-07 02:00:00',
  '2026-03-06T23:30:00Z', '2026-03-06T18:30:00-05:00',
])('reconnaît le samedi à Paris pour %s', date => {
  expect(regle(saisons)?.rangesAt(date)).toEqual(entier)
  expect(regle({ offer_type: 'HC_WEEKEND', providerName: 'EDF' })?.rangesAt(date)).toEqual(entier)
})

it.each([
  null, undefined,
  { offer_type: 'BASE' }, { offer_type: 'HC_HP' }, { offer_type: 'TEMPO' }, { offer_type: 'EJP' },
  { offer_type: 'SEASONAL', providerName: 'EDF', name: 'Zen Week-End - Option Flex' },
  // Zen Flex passe avant tout, comme sur la page Euro, même typée week-end.
  { offer_type: 'HC_WEEKEND', providerName: 'EDF', name: 'Zen Week-End - Option Flex' },
  { offer_type: 'SEASONAL', providerName: 'Autre', name: 'Tarif saisonnier' },
  { offer_type: 'SEASONAL', providerName: 'Enercoop', name: '2 saisons HP/HC' },
  { offer_type: 'BASE_WEEKEND', providerName: 'EDF' },
  { offer_type: 'BASE_WEEKEND', providerName: 'Engie' },
  { offer_type: 'BASE_WEEKEND', providerName: 'Autre' },
])('ne fixe aucune plage pour %j', offre => {
  expect(regle(offre)).toBeNull()
})
