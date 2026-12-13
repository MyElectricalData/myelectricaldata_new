import { describe, expect, it } from 'vitest'
import { effectiveOffpeakHours, isTempoOffpeakFallback, offpeakRangesResolver } from '../offpeakHours'

// MED-236 (#274) : le repli Tempo est calculé sans modifier la configuration du PDL.
describe('heures creuses Tempo par défaut', () => {
  it.each([
    ['null', null], ['undefined', undefined], ['objet vide', {}], ['plages vides', { ranges: [] }],
    ['jours entiers ignorés', { ranges: [], full_offpeak_weekdays: [5, 6] }],
    ['saisons ignorées', { ranges: [], seasons: { summer: ['13:00-15:00'], winter: ['02:00-07:00'] } }],
  ])('applique le repli sans muter : %s', (_label, config) => {
    const before = structuredClone(config)
    expect(effectiveOffpeakHours(config, 'TEMPO')).toEqual({ ranges: ['22:00-06:00'] })
    expect(isTempoOffpeakFallback(config, 'TEMPO')).toBe(true)
    expect(config).toEqual(before)
  })

  it('reconnaît aussi Tempo en minuscules', () => {
    expect(effectiveOffpeakHours(null, 'tempo')).toEqual({ ranges: ['22:00-06:00'] })
    expect(isTempoOffpeakFallback(null, 'tempo')).toBe(true)
  })

  it.each([['liste', ['23:00-07:00']], ['objet', { ranges: ['23:00-07:00'] }]])(
    'conserve la référence et le contenu de la plage lisible : %s', (_label, config) => {
      const before = structuredClone(config)
      expect(effectiveOffpeakHours(config, 'TEMPO')).toBe(config)
      expect(isTempoOffpeakFallback(config, 'TEMPO')).toBe(false)
      expect(config).toEqual(before)
    },
  )

  it.each(['HC_HP', 'BASE', null, undefined])('ne change pas la configuration pour %s', option => {
    for (const config of [null, undefined, {}, { ranges: [] }, { ranges: ['23:00-07:00'] }]) {
      const before = structuredClone(config)
      expect(effectiveOffpeakHours(config, option)).toBe(config)
      expect(isTempoOffpeakFallback(config, option)).toBe(false)
      expect(config).toEqual(before)
    }
  })

  it('résout le repli en plage 22:00-06:00', () => {
    expect(offpeakRangesResolver(effectiveOffpeakHours(null, 'TEMPO'), { ignoreSeasons: true })('2026-01-15'))
      .toEqual([{ startHour: 22, startMin: 0, endHour: 6, endMin: 0 }])
  })
})
