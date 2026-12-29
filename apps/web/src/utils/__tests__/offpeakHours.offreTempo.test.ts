import { describe, expect, it } from 'vitest'
import { effectiveOffpeakHours, ignoresPdlSeasons, TEMPO_DEFAULT_OFFPEAK } from '../offpeakHours'

describe('plages de l’offre Tempo choisie', () => {
  const plages = {
    ranges: ['23:00-07:00'],
    seasons: { since: '2026-01-01', winter: ['01:00-05:00'], summer: ['14:00-17:00'] },
    full_offpeak_weekdays: [5, 6],
  }
  const tempo = { offer_type: 'TEMPO' }

  it.each(['BASE', 'HC_HP', 'TEMPO', null])('applique 22 h-6 h avec l’option %s sans modifier les plages', option => {
    const avant = structuredClone({ plages, tempo })
    expect(effectiveOffpeakHours(plages, option, tempo)).toBe(TEMPO_DEFAULT_OFFPEAK)
    expect({ plages, tempo }).toEqual(avant)
  })

  it('ignore les saisons du PDL HC_HP avec une offre Tempo', () => {
    expect(ignoresPdlSeasons('HC_HP', tempo)).toBe(true)
  })

  it('applique les saisons du PDL avec une offre HC/HP malgré une option TEMPO périmée', () => {
    expect(ignoresPdlSeasons('TEMPO', { offer_type: 'HC_HP' })).toBe(false)
  })

  it.each([null, { offer_type: 'BASE' }])('garde la grille Tempo de l’option avec %j', offre => {
    expect(ignoresPdlSeasons('TEMPO', offre)).toBe(true)
  })

  it.each([null, { offer_type: 'BASE' }, { offer_type: 'HC_HP' }])('conserve les plages du PDL avec %j', offre => {
    expect(effectiveOffpeakHours(plages, 'HC_HP', offre)).toBe(plages)
    expect(ignoresPdlSeasons('HC_HP', offre)).toBe(false)
  })
})
