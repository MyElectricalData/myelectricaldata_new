import { describe, it, expect } from 'vitest'
import {
  EJP_PEAK_DAYS_PER_SEASON,
  ejpSeasonOf,
  findUncoloredDays,
  selectEjpPeakDays,
  type TempoColor,
} from '../simulatorCalendar'

const januaryDays = (year: number, count: number): string[] =>
  Array.from({ length: count }, (_, index) => `${year}-01-${String(index + 1).padStart(2, '0')}`)

describe('Saison EJP', () => {
  it('prévoit 22 jours de pointe par saison', () => {
    expect(EJP_PEAK_DAYS_PER_SEASON).toBe(22)
  })

  it.each(['2024-11-01', '2024-12-31', '2025-01-15', '2025-03-31'])(
    'rattache le %s à la saison débutant en 2024', day => {
      expect(ejpSeasonOf(day)).toBe(2024)
    },
  )

  it.each(['2025-04-01', '2024-10-31'])('exclut le %s des saisons EJP', day => {
    expect(ejpSeasonOf(day)).toBeNull()
  })
})

describe('Sélection des jours de pointe EJP', () => {
  it('retient 22 des 25 jours rouges de chacune des deux saisons, soit 44 jours', () => {
    const days = [...januaryDays(2024, 25), ...januaryDays(2025, 25)]
    expect(selectEjpPeakDays(days.values(), () => 'RED'))
      .toEqual(new Set([...januaryDays(2024, 22), ...januaryDays(2025, 22)]))
  })

  it('retient seulement les cinq jours rouges présents dans une saison partielle', () => {
    const days = januaryDays(2025, 5)
    expect(selectEjpPeakDays(days, () => 'RED')).toEqual(new Set(days))
  })

  it('retient les 22 jours les plus anciens malgré un ordre d’entrée mélangé', () => {
    const days = januaryDays(2025, 25)
    const mixed = [...days.slice(12), ...days.slice(0, 12)]
    expect(selectEjpPeakDays(mixed, () => 'RED')).toEqual(new Set(januaryDays(2025, 22)))
  })

  it('décompte chaque jour distinct une seule fois dans le quota', () => {
    const days = januaryDays(2025, 23)
    expect(selectEjpPeakDays([days[0], ...days], () => 'RED')).toEqual(new Set(januaryDays(2025, 22)))
  })

  it('applique le quota explicite même lorsque la saison traverse le 1er janvier', () => {
    const days = ['2025-01-01', '2024-12-31', '2024-11-01']
    expect(selectEjpPeakDays(days, () => 'RED', 2)).toEqual(new Set(['2024-11-01', '2024-12-31']))
  })

  it('écarte les jours sans rouge et les jours rouges hors saison', () => {
    const colors = new Map<string, TempoColor>([
      ['2025-01-01', 'WHITE'], ['2025-01-02', 'BLUE'], ['2025-01-03', 'RED'], ['2025-07-01', 'RED'],
    ])
    expect(selectEjpPeakDays([...colors.keys(), '2025-01-04'], day => colors.get(day)))
      .toEqual(new Set(['2025-01-03']))
  })
})

describe('Jours sans couleur Tempo', () => {
  it('renvoie une liste vide lorsque chaque jour a une couleur', () => {
    expect(findUncoloredDays(januaryDays(2025, 3), () => 'BLUE')).toEqual([])
  })

  it('trie et déduplique les jours sans couleur, été inclus', () => {
    const days = ['2025-07-01', '2025-01-02', '2025-01-01', '2025-07-01']
    expect(findUncoloredDays(days.values(), day => day === '2025-01-02' ? 'RED' : undefined))
      .toEqual(['2025-01-01', '2025-07-01'])
  })

  it('ignore juillet et conserve janvier lorsque la recherche est limitée à la saison EJP', () => {
    const days = ['2025-07-01', '2025-01-15']
    expect(findUncoloredDays(days, () => undefined, { seasonOnly: true })).toEqual(['2025-01-15'])
  })
})
