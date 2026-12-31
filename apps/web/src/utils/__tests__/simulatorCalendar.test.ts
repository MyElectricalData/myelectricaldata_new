import { describe, it, expect } from 'vitest'
import {
  EJP_PEAK_DAYS_PER_SEASON,
  aggregateTempoConsumption,
  ejpSeasonOf,
  findUncoloredDays,
  seasonColorsFetchStart,
  selectEjpPeakDays,
  tempoColorsFetchStart,
  tempoDayOf,
  tempoEnergyCost,
  type TempoAggregate,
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

describe('Jour Tempo d’un relevé en heure murale de Paris', () => {
  it.each([
    ['2025-01-16 02:00:00', '2025-01-15'],
    ['2025-01-16T05:30:00', '2025-01-15'],
    ['2025-01-16T06:00:00', '2025-01-16'],
    ['2025-01-16 23:30:00', '2025-01-16'],
    ['2025-01-16T00:00:00', '2025-01-15'],
    ['2025-01-16T02:00:00+01:00', '2025-01-15'],
    ['2025-01-16T06:00:00+01:00', '2025-01-16'],
    ['2025-01-16T07:00:00+01:00', '2025-01-16'],
    ['2025-01-01 01:00:00', '2024-12-31'],
    ['2025-03-01 02:00:00', '2025-02-28'],
    ['2024-03-01 02:00:00', '2024-02-29'],
    ['2025-10-26 02:00:00', '2025-10-25'],
    ['2025-10-26 05:30:00', '2025-10-25'],
    ['2025-10-26 06:00:00', '2025-10-26'],
    ['2025-03-30 01:30:00', '2025-03-29'],
    ['2025-03-30 03:00:00', '2025-03-29'],
    ['2025-03-30 06:00:00', '2025-03-30'],
  ])('rattache le relevé %s au jour Tempo %s', (date, day) => {
    expect(tempoDayOf(date)).toBe(day)
  })
})

describe('Début de la recherche des couleurs Tempo', () => {
  it.each([
    ['2025-01-01', '2024-12-31'],
    ['2024-03-01', '2024-02-29'],
    ['2025-10-27', '2025-10-26'],
  ])('pour une période débutant le %s, demande les couleurs dès le %s', (start, previous) => {
    expect(tempoColorsFetchStart(start)).toBe(previous)
  })
})

describe('Couleurs demandées depuis le début de la saison (MED-303)', () => {
  it.each([
    ['2026-03-01', '2025-11-01'], ['2025-12-30', '2025-11-01'], ['2025-11-02', '2025-11-01'],
    ['2025-11-01', '2025-10-31'], ['2026-04-01', '2026-03-31'], ['2026-07-15', '2026-07-14'],
  ])('pour une période débutant le %s, demande les couleurs dès le %s', (start, expected) => {
    expect(seasonColorsFetchStart(start)).toBe(expected)
  })
})

describe('Répartition de la consommation par couleur et plage Tempo', () => {
  const expectConsumption = (actual: TempoAggregate, expected: Partial<TempoAggregate>) => {
    expect(actual.blueHcKwh).toBeCloseTo(expected.blueHcKwh ?? 0)
    expect(actual.blueHpKwh).toBeCloseTo(expected.blueHpKwh ?? 0)
    expect(actual.whiteHcKwh).toBeCloseTo(expected.whiteHcKwh ?? 0)
    expect(actual.whiteHpKwh).toBeCloseTo(expected.whiteHpKwh ?? 0)
    expect(actual.redHcKwh).toBeCloseTo(expected.redHcKwh ?? 0)
    expect(actual.redHpKwh).toBeCloseTo(expected.redHpKwh ?? 0)
    expect(actual.uncoloredDays).toEqual(expected.uncoloredDays ?? [])
  }

  const halfHours = (day: string, count: number) => Array.from({ length: count }, (_, index) => {
    const hour = String(Math.floor(index / 2)).padStart(2, '0')
    const minute = index % 2 === 0 ? '00' : '30'
    return { date: `${day} ${hour}:${minute}:00`, value: 100 }
  })

  it.each(['2025-01-16 02:00:00', '2025-01-16T02:00:00+01:00'])(
    'compte %s avec la soirée rouge et la matinée suivante en bleu', date => {
      const colors = new Map<string, TempoColor>([['2025-01-15', 'RED'], ['2025-01-16', 'BLUE']])
      const points = [
        { date: '2025-01-15 23:00:00', value: 1000 },
        { date, value: 1000 },
        { date: '2025-01-16 10:00:00', value: 1000 },
      ]
      expectConsumption(aggregateTempoConsumption(points.values(), day => colors.get(day)), {
        redHcKwh: 2, blueHpKwh: 1,
      })
    },
  )

  it('compte la nuit précédant un jour rouge en heures creuses bleues', () => {
    const colors = new Map<string, TempoColor>([['2025-01-20', 'BLUE'], ['2025-01-21', 'RED']])
    const points = [{ date: '2025-01-21 03:00:00', value: 1000 }]
    expectConsumption(aggregateTempoConsumption(points, day => colors.get(day)), { blueHcKwh: 1 })
  })

  it('passe des heures creuses blanches aux heures pleines rouges à 06:00', () => {
    const colors = new Map<string, TempoColor>([['2025-01-15', 'WHITE'], ['2025-01-16', 'RED']])
    const points = [
      { date: '2025-01-16 05:30:00', value: 1000 },
      { date: '2025-01-16 06:00:00', value: 1000 },
    ]
    expectConsumption(aggregateTempoConsumption(points, day => colors.get(day)), {
      whiteHcKwh: 1, redHpKwh: 1,
    })
  })

  it('compte les deux demi-heures de la nuit du passage à l’heure d’hiver sur le samedi blanc', () => {
    const colors = new Map<string, TempoColor>([['2025-10-25', 'WHITE'], ['2025-10-26', 'BLUE']])
    const points = [
      { date: '2025-10-26 02:00:00', value: 500 },
      { date: '2025-10-26 02:30:00', value: 500 },
    ]
    expectConsumption(aggregateTempoConsumption(points, day => colors.get(day)), { whiteHcKwh: 1 })
  })

  it('compte 36 demi-heures du premier janvier lorsque la couleur de la veille manque', () => {
    const aggregate = aggregateTempoConsumption(halfHours('2025-01-01', 48), day =>
      day === '2025-01-01' ? 'BLUE' : undefined,
    )
    expectConsumption(aggregate, { blueHcKwh: 0.4, blueHpKwh: 3.2, uncoloredDays: ['2024-12-31'] })
  })

  it('compte les 48 demi-heures du premier janvier lorsque les deux couleurs sont connues', () => {
    const colors = new Map<string, TempoColor>([['2024-12-31', 'BLUE'], ['2025-01-01', 'BLUE']])
    const aggregate = aggregateTempoConsumption(halfHours('2025-01-01', 48), day => colors.get(day))
    expectConsumption(aggregate, { blueHcKwh: 1.6, blueHpKwh: 3.2 })
  })

  it('signale la veille manquante même si la période contient uniquement des relevés avant 06:00', () => {
    const aggregate = aggregateTempoConsumption(halfHours('2025-01-02', 12), day =>
      day === '2025-01-02' ? 'BLUE' : undefined,
    )
    expectConsumption(aggregate, { uncoloredDays: ['2025-01-01'] })
  })

  it('trie et déduplique les jours Tempo sans couleur pour des relevés désordonnés', () => {
    const points = [
      { date: '2025-01-03 02:00:00', value: 100 },
      { date: '2025-01-02 02:00:00', value: 100 },
      { date: '2025-01-02 23:00:00', value: 100 },
    ]
    expectConsumption(aggregateTempoConsumption(points, () => undefined), {
      uncoloredDays: ['2025-01-01', '2025-01-02'],
    })
  })

  it('renvoie des totaux nuls et aucun jour sans couleur pour une liste vide', () => {
    expectConsumption(aggregateTempoConsumption([], () => undefined), {})
  })
})

describe('Coût de l’énergie Tempo', () => {
  const prices = {
    tempo_blue_hc: 0.1325, tempo_blue_hp: 0.1612,
    tempo_white_hc: 0.1499, tempo_white_hp: 0.1871,
    tempo_red_hc: 0.1575, tempo_red_hp: 0.7060,
  }

  const costOfReading = (date: string, colors: Map<string, TempoColor>) => {
    const aggregate = aggregateTempoConsumption([{ date, value: 1000 }], day => colors.get(day))
    return tempoEnergyCost(aggregate, prices)
  }

  it('augmente le coût à 02:00 après un jour rouge', () => {
    const colors = new Map<string, TempoColor>([['2025-01-15', 'RED'], ['2025-01-16', 'BLUE']])
    const cost = costOfReading('2025-01-16 02:00:00', colors)
    expect(cost).toBeCloseTo(0.1575, 6)
    expect(cost).toBeGreaterThan(0.1325)
  })

  it('diminue le coût à 03:00 après un jour bleu', () => {
    const colors = new Map<string, TempoColor>([['2025-01-20', 'BLUE'], ['2025-01-21', 'RED']])
    const cost = costOfReading('2025-01-21 03:00:00', colors)
    expect(cost).toBeCloseTo(0.1325, 6)
    expect(cost).toBeLessThan(0.1575)
  })

  it('conserve le même coût à 23:00 le jour rouge', () => {
    const colors = new Map<string, TempoColor>([['2025-01-15', 'RED'], ['2025-01-16', 'BLUE']])
    expect(costOfReading('2025-01-15 23:00:00', colors)).toBeCloseTo(0.1575, 6)
  })

  const aggregate: TempoAggregate = {
    blueHcKwh: 1, blueHpKwh: 2, whiteHcKwh: 3, whiteHpKwh: 4, redHcKwh: 5, redHpKwh: 6,
    uncoloredDays: [],
  }

  it('additionne les six consommations valorisées à leurs tarifs respectifs', () => {
    const expected = 0.1325 + 2 * 0.1612 + 3 * 0.1499 + 4 * 0.1871 + 5 * 0.1575 + 6 * 0.7060
    expect(tempoEnergyCost(aggregate, prices)).toBeCloseTo(expected, 6)
  })

  it('compte pour zéro les tarifs absents ou nuls', () => {
    expect(tempoEnergyCost(aggregate, { tempo_blue_hp: 0.1612, tempo_red_hp: null }))
      .toBeCloseTo(2 * 0.1612, 6)
  })
})
