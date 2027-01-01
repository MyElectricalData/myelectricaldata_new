import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { formatParisDay, parisDay, parisToday } from '@/utils/offerDates'

describe.each(['Europe/Paris', 'UTC', 'America/New_York'])('MED-335, jours de Paris depuis %s', zone => {
  beforeEach(() => {
    vi.stubEnv('TZ', zone)
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-08-31T22:30:00Z'))
  })

  afterEach(() => {
    vi.useRealTimers()
    vi.unstubAllEnvs()
  })

  it.each([undefined, null, '', 'pas une date', '01/08/2026', '2026-02-31', '2026-08-01T99:00:00Z',
    '2026-09-01xxx', '2026-07-31T99:99:99'])('rend une chaîne vide pour %j', valeur => {
    expect(parisDay(valeur)).toBe('')
    expect(formatParisDay(valeur)).toBe('')
  })

  it.each([
    ['2026-08-01', '2026-08-01'],
    ['2026-07-31T22:00:00+00:00', '2026-08-01'],
    ['2026-07-31T22:00:00Z', '2026-08-01'],
    ['2026-08-31T21:59:59+00:00', '2026-08-31'],
    ['2026-01-31T23:00:00Z', '2026-02-01'],
    ['2026-02-05T00:00:00+00:00', '2026-02-05'],
  ])('situe %s au %s', (valeur, jour) => {
    expect(parisDay(valeur)).toBe(jour)
  })

  it.each(['2026-07-31T22:00:00+00:00', '2026-08-01'])('formate %s en français', valeur => {
    expect(formatParisDay(valeur)).toBe('01/08/2026')
    expect(formatParisDay(valeur, { month: 'long', year: 'numeric' })).toBe('août 2026')
    expect(formatParisDay(valeur, { day: 'numeric', month: 'short', year: 'numeric' })).toBe('1 août 2026')
  })

  it.each([
    ['2026-08-31T22:30:00Z', '2026-09-01'],
    ['2026-12-31T23:30:00Z', '2027-01-01'],
    ['2026-08-31T21:30:00Z', '2026-08-31'],
  ])('donne le jour courant à %s', (instant, jour) => {
    expect(parisToday(new Date(instant))).toBe(jour)
  })

  it('lit l’horloge sans argument', () => {
    expect(parisToday()).toBe('2026-09-01')
  })
})
