import { describe, expect, it } from 'vitest'
import { effectiveOffpeakHours, offpeakRangesResolver, TEMPO_DEFAULT_OFFPEAK, ZEN_FLEX_DEFAULT_OFFPEAK } from '../offpeakHours'
import { ZEN_FLEX_OFFPEAK_RANGES } from '../zenFlex'

describe('heures creuses Zen Flex', () => {
  const zen = { offer_type: 'SEASONAL', name: 'Zen Week-End - Option Flex', hc_schedules: null }
  const config = { ranges: ['22:00-06:00'], full_offpeak_weekdays: [5, 6], seasons: { since: '2026-01-01', summer: ['10:00-12:00'], winter: ['01:00-02:00'] } }
  it('expose une grille figée stable', () => {
    expect(ZEN_FLEX_DEFAULT_OFFPEAK).toEqual({ ranges: ['13:00-18:00', '20:00-08:00'] })
    expect(Object.isFrozen(ZEN_FLEX_DEFAULT_OFFPEAK)).toBe(true)
    expect(Object.isFrozen(ZEN_FLEX_DEFAULT_OFFPEAK.ranges)).toBe(true)
    expect(effectiveOffpeakHours(null, 'BASE', zen)).toBe(ZEN_FLEX_DEFAULT_OFFPEAK)
    expect(effectiveOffpeakHours(null, 'BASE', zen)).toBe(effectiveOffpeakHours(null, 'BASE', zen))
  })
  it.each(['BASE', 'HC_HP', 'TEMPO', null])('donne priorité à Zen Flex pour %s sans mutation', option => {
    const beforeConfig = structuredClone(config)
    const beforeOffer = structuredClone(zen)
    expect(effectiveOffpeakHours(config, option, zen)).toBe(ZEN_FLEX_DEFAULT_OFFPEAK)
    expect(config).toEqual(beforeConfig)
    expect(zen).toEqual(beforeOffer)
  })
  it.each([null, {}, { ranges: [] }, { monday: 'illisible' }, { seasons: { winter: ['01:00-02:00'] } }])('utilise le défaut si les horaires de l’offre sont illisibles : %j', hc_schedules => {
    const offer = { offer_type: 'zen_flex', hc_schedules }
    const before = structuredClone(offer)
    expect(effectiveOffpeakHours(config, 'TEMPO', offer)).toBe(ZEN_FLEX_DEFAULT_OFFPEAK)
    expect(offer).toEqual(before)
  })
  it('conserve la référence des horaires lisibles de l’offre', () => {
    const offer = { offer_type: 'ZEN_FLEX', hc_schedules: { monday: '23:00-07:00' } }
    const before = structuredClone({ offer, config })
    expect(effectiveOffpeakHours(config, 'HC_HP', offer)).toBe(offer.hc_schedules)
    expect({ offer, config }).toEqual(before)
  })
  it.each(['2026-01-15', '2026-01-17', '2026-01-18'])('résout la grille EDF le %s', day => {
    expect(offpeakRangesResolver(ZEN_FLEX_DEFAULT_OFFPEAK, { ignoreSeasons: true })(day)).toEqual(ZEN_FLEX_OFFPEAK_RANGES)
  })
  it.each([undefined, null, { offer_type: 'BASE' }, { offer_type: 'TEMPO' }])('préserve les règles existantes pour une offre non Zen Flex : %j', offer => {
    const before = structuredClone({ config, offer })
    expect(effectiveOffpeakHours(config, 'HC_HP', offer)).toBe(config)
    expect(effectiveOffpeakHours(config, 'TEMPO', offer)).toBe(config)
    expect(effectiveOffpeakHours(null, 'TEMPO', offer)).toBe(TEMPO_DEFAULT_OFFPEAK)
    expect(effectiveOffpeakHours(null, 'BASE', offer)).toBeNull()
    expect({ config, offer }).toEqual(before)
  })
  it('préserve les règles sans troisième argument', () => {
    expect(effectiveOffpeakHours(config, 'HC_HP')).toBe(config)
    expect(effectiveOffpeakHours(null, 'TEMPO')).toBe(TEMPO_DEFAULT_OFFPEAK)
  })
})
