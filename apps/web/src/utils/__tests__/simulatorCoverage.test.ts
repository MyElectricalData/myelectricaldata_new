import { describe, it, expect } from 'vitest'
import { computeSimulatorCoverage, coveredDaysFromReadings, describeSimulatorCoverage, localToday, COVERAGE_TRAILING_TOLERANCE_DAYS } from '../simulatorCoverage'

const range = (from: string, to: string): string[] => {
  const days: string[] = []
  const end = new Date(to + 'T00:00:00Z').getTime()
  for (let time = new Date(from + 'T00:00:00Z').getTime(); time <= end; time += 24 * 60 * 60 * 1000) {
    days.push(new Date(time).toISOString().slice(0, 10))
  }
  return days
}

describe('Tolérance de fin de plage', () => {
  it('accorde trois jours pour le retard des relevés Enedis', () => {
    expect(COVERAGE_TRAILING_TOLERANCE_DAYS).toBe(3)
  })
})

describe('Jours couverts par les relevés', () => {
  it.each(['2025-08-01 00:00:00', '2025-08-01T23:30:00', '2025-08-01'])(
    'extrait le jour du relevé %s',
    date => {
      expect(coveredDaysFromReadings([{ date }])).toEqual(new Set(['2025-08-01']))
    },
  )

  it('regroupe les relevés du même jour et conserve chaque jour distinct', () => {
    const readings = [
      { date: '2025-08-01 00:00:00' },
      { date: '2025-08-01T23:30:00' },
      { date: '2025-08-01' },
      { date: '2025-08-02' },
    ]
    expect(coveredDaysFromReadings(readings)).toEqual(new Set(['2025-08-01', '2025-08-02']))
  })

  it('rattache le relevé de 23 h 30 au jour de début de son intervalle', () => {
    expect(coveredDaysFromReadings([{ date: '2025-08-01 23:30:00' }])).toEqual(new Set(['2025-08-01']))
  })

  it('renvoie un ensemble vide en l’absence de relevés', () => {
    expect(coveredDaysFromReadings([])).toEqual(new Set())
  })
})

describe('Couverture du simulateur', () => {
  it('couvre toute l’année 2025 sans alerte', () => {
    const start = '2025-01-01'
    const end = '2025-12-31'
    expect(computeSimulatorCoverage(start, end, range(start, end))).toEqual({
      requestedStart: start,
      requestedEnd: end,
      requestedDays: 365,
      coveredDays: 365,
      firstCoveredDay: start,
      lastCoveredDay: end,
      missingLeadingDays: 0,
      missingGapDays: 0,
      missingTrailingDays: 0,
      toleratedTrailingDays: 0,
      missingDays: 0,
      missingBeforeOldestAvailable: 0,
      isPartial: false,
    })
  })

  it('signale les 227 jours précédant août sur l’année glissante de l’issue #279', () => {
    const days = range('2026-08-01', '2026-12-16')
    expect(computeSimulatorCoverage('2025-12-17', '2026-12-16', days)).toMatchObject({
      requestedDays: 365,
      coveredDays: 138,
      firstCoveredDay: '2026-08-01',
      lastCoveredDay: '2026-12-16',
      missingLeadingDays: 227,
      missingDays: 227,
      isPartial: true,
    })
  })

  it('signale le début manquant d’une année Tempo couverte à partir du 15 janvier', () => {
    const days = range('2026-01-15', '2026-08-31')
    expect(computeSimulatorCoverage('2025-09-01', '2026-08-31', days)).toMatchObject({
      missingLeadingDays: 136,
      missingDays: 136,
      isPartial: true,
    })
  })

  it('signale le début manquant d’une année civile couverte à partir du 1er juin', () => {
    const days = range('2025-06-01', '2025-12-31')
    expect(computeSimulatorCoverage('2025-01-01', '2025-12-31', days)).toMatchObject({
      missingLeadingDays: 151,
      missingDays: 151,
      isPartial: true,
    })
  })

  it('tolère les trois derniers jours manquants de l’année glissante', () => {
    const days = range('2025-12-17', '2026-12-13')
    expect(computeSimulatorCoverage('2025-12-17', '2026-12-16', days)).toMatchObject({
      lastCoveredDay: '2026-12-13',
      missingTrailingDays: 3,
      toleratedTrailingDays: 3,
      missingDays: 0,
      isPartial: false,
    })
  })

  it('signale les quatre derniers jours manquants dès que la tolérance est dépassée', () => {
    const days = range('2025-12-17', '2026-12-12')
    expect(computeSimulatorCoverage('2025-12-17', '2026-12-16', days)).toMatchObject({
      missingTrailingDays: 4,
      toleratedTrailingDays: 0,
      missingDays: 4,
      isPartial: true,
    })
  })

  it('signale un seul jour manquant en fin de plage avec une tolérance nulle', () => {
    const days = range('2026-12-01', '2026-12-15')
    expect(computeSimulatorCoverage('2026-12-01', '2026-12-16', days, { trailingToleranceDays: 0 })).toMatchObject({
      missingTrailingDays: 1,
      toleratedTrailingDays: 0,
      missingDays: 1,
      isPartial: true,
    })
  })

  it('détecte le 14 juillet manquant entre deux jours couverts', () => {
    const days = range('2025-01-01', '2025-12-31').filter(day => day !== '2025-07-14')
    expect(computeSimulatorCoverage('2025-01-01', '2025-12-31', days)).toMatchObject({
      firstCoveredDay: '2025-01-01',
      lastCoveredDay: '2025-12-31',
      missingGapDays: 1,
      missingDays: 1,
      isPartial: true,
    })
  })

  it('compte les dix jours manquants du 1er au 10 mars inclus', () => {
    const days = range('2025-01-01', '2025-12-31').filter(day => day < '2025-03-01' || day > '2025-03-10')
    expect(computeSimulatorCoverage('2025-01-01', '2025-12-31', days)).toMatchObject({
      missingGapDays: 10,
      missingDays: 10,
      isPartial: true,
    })
  })

  it('additionne le début manquant et le trou intérieur même si la fin est tolérée', () => {
    const days = ['2025-01-03', '2025-01-04', '2025-01-06', '2025-01-07']
    expect(computeSimulatorCoverage('2025-01-01', '2025-01-10', days)).toMatchObject({
      coveredDays: 4,
      missingLeadingDays: 2,
      missingGapDays: 1,
      missingTrailingDays: 3,
      toleratedTrailingDays: 3,
      missingDays: 3,
      isPartial: true,
    })
  })

  it('compte toute la plage en début manquant quand aucun jour n’est couvert', () => {
    expect(computeSimulatorCoverage('2025-01-01', '2025-01-03', [])).toMatchObject({
      requestedDays: 3,
      coveredDays: 0,
      firstCoveredDay: null,
      lastCoveredDay: null,
      missingLeadingDays: 3,
      missingGapDays: 0,
      missingTrailingDays: 0,
      toleratedTrailingDays: 0,
      missingDays: 3,
      isPartial: true,
    })
  })

  it('ignore les jours hors plage et les doublons quelle que soit leur position dans l’itérable', () => {
    const days = ['2025-01-05', '2025-01-03', '2024-12-31', '2025-01-02', '2025-01-03']
    expect(computeSimulatorCoverage('2025-01-01', '2025-01-04', days.values())).toMatchObject({
      requestedDays: 4,
      coveredDays: 2,
      firstCoveredDay: '2025-01-02',
      lastCoveredDay: '2025-01-03',
      missingLeadingDays: 1,
      missingGapDays: 0,
      missingTrailingDays: 1,
      toleratedTrailingDays: 1,
      missingDays: 1,
      isPartial: true,
    })
  })

  it('compte les 366 jours de l’année bissextile 2024', () => {
    const days = range('2024-01-01', '2024-12-31')
    expect(computeSimulatorCoverage('2024-01-01', '2024-12-31', days)).toMatchObject({
      requestedDays: 366,
      coveredDays: 366,
      missingDays: 0,
      isPartial: false,
    })
  })

  it('compte quatre jours du 29 mars au 1er avril malgré le passage à l’heure d’été', () => {
    const days = range('2025-03-29', '2025-04-01')
    expect(computeSimulatorCoverage('2025-03-29', '2025-04-01', days)).toMatchObject({
      requestedDays: 4,
      coveredDays: 4,
      missingDays: 0,
      isPartial: false,
    })
  })

  it('compte les jours manquants strictement antérieurs à la première date disponible', () => {
    const days = range('2025-06-01', '2025-12-31')
    const options = { oldestAvailableDate: '2025-03-01' }
    expect(computeSimulatorCoverage('2025-01-01', '2025-12-31', days, options)).toMatchObject({
      missingBeforeOldestAvailable: 59,
      missingDays: 151,
    })
  })

  it('exclut les jours déjà couverts du décompte antérieur à la première date disponible', () => {
    const days = ['2025-01-02', '2025-01-04']
    const options = { oldestAvailableDate: '2025-01-04' }
    expect(computeSimulatorCoverage('2025-01-01', '2025-01-04', days, options).missingBeforeOldestAvailable).toBe(2)
  })

  it('renvoie zéro jour antérieur quand la première date disponible est omise', () => {
    const days = range('2025-06-01', '2025-12-31')
    expect(computeSimulatorCoverage('2025-01-01', '2025-12-31', days).missingBeforeOldestAvailable).toBe(0)
  })

  it.each([null, '2024-12-31'])('renvoie zéro jour antérieur avec la première date disponible %s', oldestAvailableDate => {
    const days = range('2025-06-01', '2025-12-31')
    const coverage = computeSimulatorCoverage('2025-01-01', '2025-12-31', days, { oldestAvailableDate })
    expect(coverage.missingBeforeOldestAvailable).toBe(0)
  })
})

describe('Texte de l’avertissement de couverture', () => {
  it('ne dit rien pour une année complète', () => {
    const coverage = computeSimulatorCoverage('2025-01-01', '2025-12-31', range('2025-01-01', '2025-12-31'))
    expect(describeSimulatorCoverage(coverage)).toBeNull()
  })

  it('donne la plage réellement couverte et le nombre de jours pour l’issue #279', () => {
    const coverage = computeSimulatorCoverage('2025-12-17', '2026-12-16', range('2026-08-01', '2026-12-16'))
    const lines = describeSimulatorCoverage(coverage)
    expect(lines?.[0]).toBe(
      'Seuls 138 jours sur 365 ont des données : la simulation couvre du 1 août 2026 au 16 décembre 2026, ' +
        'pas toute la période demandée (17 décembre 2025 au 16 décembre 2026).',
    )
    expect(lines?.[1]).toBe('227 jours manquants (227 jours en début de période) : les coûts sont calculés sans eux.')
    expect(lines).toHaveLength(2)
  })

  it('cite la première date disponible quand des jours manquants la précèdent', () => {
    const coverage = computeSimulatorCoverage('2025-01-01', '2025-12-31', range('2025-06-01', '2025-12-31'), {
      oldestAvailableDate: '2025-03-01',
    })
    expect(describeSimulatorCoverage(coverage, '2025-03-01')?.[2]).toBe(
      'Enedis ne fournit pas de données avant le 1 mars 2025 (59 jours de la période ne pourront pas être récupérés).',
    )
  })

  it('accorde au singulier un jour isolé manquant en cours de période', () => {
    const days = range('2025-01-01', '2025-12-31').filter(day => day !== '2025-07-14')
    const coverage = computeSimulatorCoverage('2025-01-01', '2025-12-31', days)
    expect(describeSimulatorCoverage(coverage)?.[1]).toBe('1 jour manquant (1 jour sans mesure en cours de période) : les coûts sont calculés sans eux.')
  })
})

describe('Tolérance de fin réservée aux jours récents (revue MED-255)', () => {
  it('tolère les trois derniers jours de l’année glissante demandée la veille', () => {
    const days = range('2025-12-17', '2026-12-13')
    expect(computeSimulatorCoverage('2025-12-17', '2026-12-16', days, { today: '2026-12-17' })).toMatchObject({
      toleratedTrailingDays: 3,
      isPartial: false,
    })
  })

  it('signale les trois derniers jours manquants d’une année ancienne', () => {
    const days = range('2025-01-01', '2025-12-28')
    expect(computeSimulatorCoverage('2025-01-01', '2025-12-31', days, { today: '2026-12-17' })).toMatchObject({
      missingTrailingDays: 3,
      toleratedTrailingDays: 0,
      missingDays: 3,
      isPartial: true,
    })
  })

  it('tolère les trois derniers jours d’une année glissante qui finit à J-2', () => {
    const days = range('2025-12-17', '2026-12-13')
    expect(computeSimulatorCoverage('2025-12-17', '2026-12-16', days, { today: '2026-12-18' })).toMatchObject({
      toleratedTrailingDays: 3,
      isPartial: false,
    })
  })

  it('signale une fin manquante sur une plage terminée depuis plus de six jours', () => {
    const days = range('2026-12-01', '2026-12-08')
    expect(computeSimulatorCoverage('2026-12-01', '2026-12-10', days, { today: '2026-12-17' })).toMatchObject({
      missingTrailingDays: 2,
      toleratedTrailingDays: 0,
      isPartial: true,
    })
  })

  it('donne le jour local au format YYYY-MM-DD', () => {
    expect(localToday(new Date(2026, 0, 5, 23, 30))).toBe('2026-01-05')
  })
})
