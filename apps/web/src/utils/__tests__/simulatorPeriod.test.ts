import { describe, it, expect } from 'vitest'
import {
  availableSimulationYears,
  cacheDayRange,
  resolveInitialPeriod,
  simulationMinDate,
  yearPeriod,
} from '../simulatorPeriod'

describe('Plage des relevés en cache', () => {
  it('extrait les jours extrêmes de relevés désordonnés', () => {
    const readings = [
      { date: '2023-07-14' },
      { date: '2025-08-01T23:30:00' },
      { date: '2021-03-15 00:00:00' },
      { date: '2024-06-10' },
    ]
    expect(cacheDayRange(readings.values())).toEqual({ first: '2021-03-15', last: '2025-08-01' })
  })

  it('accepte une date sans heure comme unique relevé', () => {
    expect(cacheDayRange([{ date: '2025-08-01' }])).toEqual({ first: '2025-08-01', last: '2025-08-01' })
  })

  it('renvoie null sans relevé', () => {
    expect(cacheDayRange([])).toBeNull()
  })
})

describe('Années disponibles pour la simulation', () => {
  it('inclut les deux années partielles et trie toutes les années par ordre décroissant', () => {
    expect(availableSimulationYears({ first: '2021-03-15', last: '2025-12-20' }))
      .toEqual([2025, 2024, 2023, 2022, 2021])
  })

  it('renvoie une liste vide sans plage', () => {
    expect(availableSimulationYears(null)).toEqual([])
  })
})

describe('Période d’une année civile', () => {
  it('couvre toute une année passée', () => {
    expect(yearPeriod(2023, '2025-03-01')).toEqual({ start: '2023-01-01', end: '2023-12-31' })
  })

  it('arrête l’année courante à la veille du jour fourni', () => {
    expect(yearPeriod(2024, '2024-03-01')).toEqual({ start: '2024-01-01', end: '2024-02-29' })
  })

  it('conserve une fin antérieure au début le 1er janvier', () => {
    expect(yearPeriod(2025, '2025-01-01')).toEqual({ start: '2025-01-01', end: '2024-12-31' })
  })
})

describe('Période initiale du simulateur', () => {
  const range = { first: '2019-01-01', last: '2023-06-30' }
  const recent = { start: '2025-09-01', end: '2026-08-31' }

  it('conserve la préférence comprise dans le cache', () => {
    const preferred = { start: '2021-03-01', end: '2021-03-31' }
    expect(resolveInitialPeriod(preferred, range)).toEqual({ ...preferred, fallback: false })
  })

  it.each([
    { start: '2018-12-01', end: '2019-01-01' },
    { start: '2023-06-30', end: '2024-06-30' },
  ])('conserve toute la préférence du $start au $end pour un seul jour commun', preferred => {
    expect(resolveInitialPeriod(preferred, range)).toEqual({ ...preferred, fallback: false })
  })

  it('utilise les 365 derniers jours du cache ancien lorsque la préférence est trop récente', () => {
    expect(resolveInitialPeriod(recent, range)).toEqual({ start: '2022-07-01', end: '2023-06-30', fallback: true })
  })

  it('limite le repli au premier jour du cache court', () => {
    expect(resolveInitialPeriod(recent, { first: '2023-04-01', last: '2023-06-30' }))
      .toEqual({ start: '2023-04-01', end: '2023-06-30', fallback: true })
  })

  it('compte le 29 février parmi les 365 jours du repli', () => {
    expect(resolveInitialPeriod(recent, { first: '2020-01-01', last: '2024-06-30' }))
      .toEqual({ start: '2023-07-02', end: '2024-06-30', fallback: true })
  })

  it('conserve la préférence sans cache', () => {
    expect(resolveInitialPeriod(recent, null)).toEqual({ ...recent, fallback: false })
  })
})

describe('Date minimale de simulation', () => {
  it('privilégie le cache même si la première disponibilité est plus ancienne', () => {
    const range = { first: '2021-03-15', last: '2025-12-20' }
    expect(simulationMinDate(range, '2019-01-01', '2018-01-01')).toBe('2021-03-15')
  })

  it('extrait le jour de première disponibilité sans cache', () => {
    expect(simulationMinDate(null, '2019-01-01T23:30:00', '2018-01-01')).toBe('2019-01-01')
  })

  it('extrait le jour d’activation sans date de première disponibilité', () => {
    expect(simulationMinDate(null, null, '2018-01-01 12:00:00')).toBe('2018-01-01')
  })

  it('renvoie undefined sans aucune date', () => {
    expect(simulationMinDate(null)).toBeUndefined()
  })
})

describe('Historique troué : jours réellement couverts (revue MED-264)', () => {
  const range = { first: '2024-01-01', last: '2026-12-15' }
  const covered = new Set(['2024-01-01', '2024-06-15', '2026-03-01', '2026-12-15'])

  it('ne propose pas une année sans aucun relevé entre les deux bornes du cache', () => {
    expect(availableSimulationYears(range, covered)).toEqual([2026, 2024])
  })

  it('replie la préférence qui tombe dans le trou sur les 12 derniers mois du cache', () => {
    expect(resolveInitialPeriod({ start: '2025-01-01', end: '2025-12-31' }, range, covered))
      .toEqual({ start: '2025-12-16', end: '2026-12-15', fallback: true })
  })

  it('garde la préférence qui contient au moins un jour couvert', () => {
    expect(resolveInitialPeriod({ start: '2024-06-01', end: '2024-06-30' }, range, covered))
      .toEqual({ start: '2024-06-01', end: '2024-06-30', fallback: false })
  })
})
