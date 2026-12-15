import { describe, it, expect } from 'vitest'
import { billedMonthsFromDays, describeSubscriptionPeriod, formatMonthlyPrice } from '../simulatorSubscription'

const range = (from: string, to: string): string[] => {
  const days: string[] = []
  const end = new Date(to + 'T00:00:00Z').getTime()
  for (let time = new Date(from + 'T00:00:00Z').getTime(); time <= end; time += 24 * 60 * 60 * 1000) {
    days.push(new Date(time).toISOString().slice(0, 10))
  }
  return days
}

describe('billedMonthsFromDays', () => {
  it('compte 12 mois pour les années complètes 2024 et 2025', () => {
    expect(billedMonthsFromDays(range('2024-01-01', '2024-12-31'))).toBeCloseTo(12, 10)
    expect(billedMonthsFromDays(range('2025-01-01', '2025-12-31'))).toBeCloseTo(12, 10)
  })

  it('compte 12 mois pour une année glissante', () => {
    expect(billedMonthsFromDays(range('2024-12-15', '2025-12-14'))).toBeCloseTo(12, 10)
  })

  it('compte 12 mois pour une année glissante qui traverse deux février de durées différentes (revue MED-242)', () => {
    // Prorata calendaire brut : 15/29 + 14/28 = 12,02 mois, ou 14/28 + 14/29 = 11,98 mois.
    expect(billedMonthsFromDays(range('2024-02-15', '2025-02-14'))).toBe(12)
    expect(billedMonthsFromDays(range('2027-02-15', '2028-02-14'))).toBe(12)
    expect(billedMonthsFromDays(range('2024-02-29', '2025-02-28'))).toBe(12)
  })

  it('garde le prorata calendaire pour une année glissante trouée', () => {
    const days = range('2024-02-15', '2025-02-14').filter(day => day !== '2024-07-14')
    expect(billedMonthsFromDays(days)).toBeCloseTo(11 + 15 / 29 + 14 / 28 - 1 / 31, 10)
  })

  it('compte 5 mois pour la saison Tempo', () => {
    expect(billedMonthsFromDays(range('2025-11-01', '2026-03-31'))).toBeCloseTo(5, 10)
  })

  it('proratise chaque mois selon son nombre de jours', () => {
    const days = range('2025-11-05', '2025-12-15')
    expect(days).toHaveLength(41)
    expect(billedMonthsFromDays(days)).toBeCloseTo(26 / 30 + 15 / 31, 10)
    expect(billedMonthsFromDays(days)).toBeCloseTo(1.35, 2)
  })

  it('déduit les jours manquants de février dans une année complète', () => {
    const missing = new Set(range('2025-02-10', '2025-02-19'))
    const days = range('2025-01-01', '2025-12-31').filter(day => !missing.has(day))
    expect(billedMonthsFromDays(days)).toBeCloseTo(12 - 10 / 28, 10)
  })

  it('tient compte du 29 février des années bissextiles', () => {
    expect(billedMonthsFromDays(range('2024-02-01', '2024-02-29'))).toBeCloseTo(1, 10)
    expect(billedMonthsFromDays(range('2024-02-01', '2024-02-28'))).toBeCloseTo(28 / 29, 10)
  })

  it('ignore les doublons et accepte les jours dans un ordre quelconque', () => {
    const days = range('2025-11-05', '2025-12-15')
    expect(billedMonthsFromDays([...days].reverse().concat(days))).toBeCloseTo(billedMonthsFromDays(days), 10)
  })

  it('ignore les chaînes invalides', () => {
    const days = ['2025-02-01', '2025-03-01']
    expect(billedMonthsFromDays([...days, '', 'abc', '2025-13-01', '2025-02-30'])).toBeCloseTo(billedMonthsFromDays(days), 10)
  })

  it('retourne zéro pour une liste vide', () => {
    expect(billedMonthsFromDays([])).toBe(0)
  })

  it('corrige le calcul annuel fondé sur la durée moyenne des mois', () => {
    // Ancien défaut : 365 / 30.44 ne donne pas 12 mois pour une année complète.
    expect(365 / 30.44).not.toBe(12)
    expect(billedMonthsFromDays(range('2025-01-01', '2025-12-31'))).toBeCloseTo(12, 10)
  })
})

describe('describeSubscriptionPeriod', () => {
  it('décrit une période annuelle lorsque les mois arrondis valent 12', () => {
    for (const months of [12, 11.999999, 12.004]) {
      expect(describeSubscriptionPeriod(months, 365)).toEqual({
        isAnnual: true,
        monthsText: '12 mois',
        costSuffix: '€/an',
        periodText: 'annuel',
      })
    }
  })

  it('décrit 11,99 mois comme une période non annuelle', () => {
    expect(describeSubscriptionPeriod(11.99, 364)).toEqual({
      isAnnual: false,
      monthsText: '11,99 mois',
      costSuffix: '€',
      periodText: 'sur la période (364 jours)',
    })
  })

  it('formate les mois et les jours pour une période partielle', () => {
    expect(describeSubscriptionPeriod(1.3505, 41)).toEqual({
      isAnnual: false,
      monthsText: '1,35 mois',
      costSuffix: '€',
      periodText: 'sur la période (41 jours)',
    })
  })

  it('retire les zéros décimaux inutiles', () => {
    expect(describeSubscriptionPeriod(5, 151).monthsText).toBe('5 mois')
    expect(describeSubscriptionPeriod(1.5, 45).monthsText).toBe('1,5 mois')
  })

  it('emploie le singulier pour un jour', () => {
    expect(describeSubscriptionPeriod(1 / 31, 1).periodText).toBe('sur la période (1 jour)')
  })
})

describe('formatMonthlyPrice', () => {
  it('garde au moins deux décimales', () => {
    expect(formatMonthlyPrice(12.3)).toBe('12.30')
    expect(formatMonthlyPrice('15.60000')).toBe('15.60')
  })

  it('montre jusqu\'à cinq décimales pour que prix × mois retombe sur le total (revue MED-242)', () => {
    expect(formatMonthlyPrice(12.345)).toBe('12.345')
    expect(formatMonthlyPrice('13.02750')).toBe('13.0275')
    expect(formatMonthlyPrice(12.34567)).toBe('12.34567')
  })

  it('rend 0.00 pour une valeur absente ou illisible', () => {
    expect(formatMonthlyPrice(undefined)).toBe('0.00')
    expect(formatMonthlyPrice(null)).toBe('0.00')
    expect(formatMonthlyPrice('abc')).toBe('0.00')
  })
})
