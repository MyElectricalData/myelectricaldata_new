import { describe, expect, it } from 'vitest'
import { isFullOffpeakDay, isOffpeakHourInConfig, isOffpeakTime, isTempoOption, offpeakConfigResolver, offpeakFraction, offpeakRangesResolver, parseFullOffpeakDays, parseOffpeakHours, parseOffpeakSeasons, seasonOf } from '../offpeakHours'

// Contrat dont les plages HC ne tombent pas sur la demi-heure (cas réel comparé au ZLinky)
const DECALEES = parseOffpeakHours({ ranges: ['23:32-05:32', '14:32-16:32'] })
const CALEES = parseOffpeakHours({ ranges: ['22:00-06:00'] })

describe('offpeakFraction', () => {
  it('répartit au prorata un créneau où commence une plage HC', () => {
    // 23h30-0h00 : 28 minutes en HC sur 30
    expect(offpeakFraction(23, 30, 30, DECALEES)).toBeCloseTo(28 / 30)
  })

  it('répartit au prorata un créneau où finit une plage HC', () => {
    // 5h30-6h00 : 2 minutes en HC sur 30
    expect(offpeakFraction(5, 30, 30, DECALEES)).toBeCloseTo(2 / 30)
    // 16h30-17h00 : 2 minutes en HC
    expect(offpeakFraction(16, 30, 30, DECALEES)).toBeCloseTo(2 / 30)
  })

  it('donne 0 ou 1 pour un créneau entièrement HP ou HC', () => {
    expect(offpeakFraction(2, 0, 30, DECALEES)).toBe(1)
    expect(offpeakFraction(10, 0, 30, DECALEES)).toBe(0)
  })

  it('donne le même résultat que isOffpeakTime pour des plages calées sur la demi-heure', () => {
    for (let t = 0; t < 1440; t += 30) {
      const hour = Math.floor(t / 60)
      const minute = t % 60
      expect(offpeakFraction(hour, minute, 30, CALEES)).toBe(isOffpeakTime(hour, minute, CALEES) ? 1 : 0)
    }
  })

  it('suit le pas du relevé (15 minutes) et passe minuit', () => {
    expect(offpeakFraction(23, 30, 15, DECALEES)).toBeCloseTo(13 / 15)
    expect(offpeakFraction(23, 45, 30, CALEES)).toBe(1)
  })

  it('retrouve la journée du compteur : 6 h de HC sur 24 h', () => {
    let hc = 0
    for (let t = 0; t < 1440; t += 30) hc += offpeakFraction(Math.floor(t / 60), t % 60, 30, DECALEES) * 30
    expect(hc).toBe(8 * 60)
  })
})

describe('heures creuses saisonnières', () => {
  const config = {
    ranges: ['22:00-06:00'],
    seasons: { since: '2026-11-01', winter: ['00:00-06:00', '22:00-24:00'], summer: ['02:00-06:00', '11:00-15:00'] },
  }

  it('saison : été du 1er avril au 31 octobre', () => {
    expect(seasonOf(new Date(2027, 2, 31))).toBe('winter')
    expect(seasonOf(new Date(2027, 3, 1))).toBe('summer')
    expect(seasonOf(new Date(2027, 9, 31))).toBe('summer')
    expect(seasonOf(new Date(2027, 10, 1))).toBe('winter')
  })

  it('les plages habituelles ignorent la clé seasons', () => {
    expect(parseOffpeakHours(config)).toEqual([{ startHour: 22, startMin: 0, endHour: 6, endMin: 0 }])
  })

  it('plages selon la saison, à partir de la date de début', () => {
    const at = offpeakRangesResolver(config)
    const midi = (d: Date) => isOffpeakTime(12, 0, at(d))
    const soir = (d: Date) => isOffpeakTime(23, 0, at(d))
    expect(midi(new Date(2026, 9, 31))).toBe(false) // avant la date de début : habituelles
    expect(soir(new Date(2026, 9, 31))).toBe(true)
    expect(midi(new Date(2027, 6, 14))).toBe(true) // été
    expect(soir(new Date(2027, 6, 14))).toBe(false)
    expect(midi(new Date(2027, 0, 14))).toBe(false) // hiver
    expect(soir(new Date(2027, 0, 14))).toBe(true)
  })

  it('sans saison saisie : plages habituelles', () => {
    expect(parseOffpeakSeasons({ ranges: ['22:00-06:00'] })).toBeNull()
    expect(parseOffpeakSeasons({ ranges: ['22:00-06:00'], seasons: { summer: [], winter: [] } })).toBeNull()
    const at = offpeakRangesResolver({ ranges: ['22:00-06:00'], seasons: { summer: ['11:00-17:00'] } })
    expect(at(new Date(2027, 0, 14))).toEqual(parseOffpeakHours(['22:00-06:00']))
    expect(isOffpeakTime(12, 0, at(new Date(2020, 5, 1)))).toBe(true) // pas de date de début
  })

  it('offre Tempo : plages habituelles toute l\'année', () => {
    expect(isTempoOption('TEMPO')).toBe(true)
    expect(isTempoOption('HC_HP')).toBe(false)
    const at = offpeakRangesResolver(config, { ignoreSeasons: true })
    expect(at(new Date(2027, 6, 14))).toEqual(parseOffpeakHours(['22:00-06:00']))
  })
})

// Jour de l'API (jour de Paris d'Enedis) : la bascule ne dépend pas du fuseau du navigateur (#218, MED-146).
// Ce fichier est aussi joué sous TZ=Pacific/Auckland (cf. journal de MED-146).
describe('heures creuses saisonnières au jour de l API', () => {
  const raw = {
    ranges: ['22:00-06:00'],
    seasons: { since: '2026-11-01', winter: ['02:00-06:00', '14:00-16:00'], summer: ['11:00-15:00'] },
  }

  it('bascule le 1er avril et le 1er novembre, jour de Paris lu dans la chaîne', () => {
    expect(seasonOf('2027-03-31T23:30:00')).toBe('winter')
    expect(seasonOf('2027-04-01T00:00:00')).toBe('summer')
    expect(seasonOf('2027-10-31 23:30:00')).toBe('summer')
    expect(seasonOf('2027-11-01')).toBe('winter')
  })

  it('date de début comparée au jour de l API', () => {
    const at = offpeakRangesResolver(raw)
    expect(at('2026-10-31T23:30:00')).toEqual(parseOffpeakHours(['22:00-06:00']))
    expect(at('2026-11-01T00:00:00')).toEqual(parseOffpeakHours(['02:00-06:00', '14:00-16:00']))
    expect(at('2027-03-31T23:30:00')).toEqual(parseOffpeakHours(['02:00-06:00', '14:00-16:00']))
    expect(at('2027-04-01T00:00:00')).toEqual(parseOffpeakHours(['11:00-15:00']))
  })

  it('simulateur : configuration brute du jour, inchangée sans saisons', () => {
    const plain = { ranges: ['22:30-06:30'] }
    expect(offpeakConfigResolver(plain)('2027-07-14')).toBe(plain)
    expect(offpeakConfigResolver(['22:00-06:00'])('2027-07-14')).toEqual(['22:00-06:00'])
    expect(offpeakConfigResolver(undefined)('2027-07-14')).toBeUndefined()

    const at = offpeakConfigResolver(raw)
    expect(at('2026-10-31')).toBe(raw) // avant la date de début
    expect(at('2026-12-15')).toEqual(['02:00-06:00', '14:00-16:00'])
    expect(at('2027-07-14')).toEqual(['11:00-15:00'])

    // saison sans plage : configuration habituelle
    const winterOnly = { ranges: ['22:00-06:00'], seasons: { winter: ['02:00-06:00'] } }
    expect(offpeakConfigResolver(winterOnly)('2027-07-14')).toBe(winterOnly)
    expect(offpeakConfigResolver(winterOnly)('2027-01-14')).toEqual(['02:00-06:00'])
  })
})

describe('isOffpeakHourInConfig (simulateur, classement par heure entière)', () => {
  it('une heure hors de toutes les plages lues est HP : pas de HC la nuit pour un hiver en 13h-15h', () => {
    expect(isOffpeakHourInConfig(14, ['13:00-15:00'])).toBe(true)
    expect(isOffpeakHourInConfig(23, ['13:00-15:00'])).toBe(false)
    expect(isOffpeakHourInConfig(3, ['13:00-15:00'])).toBe(false)
    const summer = { ranges: ['02:00-06:00', '11:00-15:00'] }
    expect([3, 12, 23, 0, 8].map((h) => isOffpeakHourInConfig(h, summer))).toEqual([true, true, false, false, false])
  })

  it('plages habituelles : 22h-6h, minuit compris', () => {
    const base = ['22:00-06:00']
    expect([23, 0, 5, 6, 12, 21].map((h) => isOffpeakHourInConfig(h, base))).toEqual([true, true, true, false, false, false])
  })

  it('sans plage lisible : 22h-6h par défaut', () => {
    for (const config of [undefined, [], { ranges: [] }, { seasons: { winter: ['13:00-15:00'] } }]) {
      expect(isOffpeakHourInConfig(23, config as never)).toBe(true)
      expect(isOffpeakHourInConfig(12, config as never)).toBe(false)
    }
  })

  it('formats Enedis bruts et clé seasons ignorée', () => {
    expect(isOffpeakHourInConfig(2, { default: 'HC (2H30-6H30;13H00-15H00)' })).toBe(true)
    expect(isOffpeakHourInConfig(23, { default: 'HC (22H00-6H00)', seasons: { winter: ['13:00-15:00'] } } as never)).toBe(true)
    expect(isOffpeakHourInConfig(14, { ranges: ['22:00-06:00'], seasons: { winter: ['13:00-15:00'] } } as never)).toBe(false)
  })
})

describe('jours entièrement HC (full_offpeak_weekdays, 0 = lundi)', () => {
  it('ne garde que les entiers 0 à 6, sans doublon, triés', () => {
    expect(parseFullOffpeakDays({ full_offpeak_weekdays: [6, 0, 9, -1, 2.5, 'x', 2, 2] })).toEqual([0, 2, 6])
  })

  it('sans champ ou liste invalide : aucun jour entier', () => {
    expect(parseFullOffpeakDays({ ranges: ['22:00-06:00'] })).toEqual([])
    expect(parseFullOffpeakDays({ full_offpeak_weekdays: 'lundi' })).toEqual([])
    expect(parseFullOffpeakDays(undefined)).toEqual([])
  })

  it('lundi vaut 0 et dimanche vaut 6 (et non 0)', () => {
    // 2026-12-07 est un lundi, 2026-12-06 un dimanche
    expect(isFullOffpeakDay('2026-12-07', { full_offpeak_weekdays: [0] })).toBe(true)
    expect(isFullOffpeakDay('2026-12-06', { full_offpeak_weekdays: [0] })).toBe(false)
    expect(isFullOffpeakDay('2026-12-06', { full_offpeak_weekdays: [6] })).toBe(true)
    expect(isFullOffpeakDay('2026-12-07', { full_offpeak_weekdays: [6] })).toBe(false)
  })

  it('une chaîne AAAA-MM-JJT00:30 garde le jour de Paris', () => {
    expect(isFullOffpeakDay('2026-12-07T00:30:00', { full_offpeak_weekdays: [0] })).toBe(true)
  })
})

describe('jour entièrement HC (full_offpeak_weekdays)', () => {
  // 2027-01-18 et 2027-07-19 sont des lundis ; 2027-01-19 est un mardi
  const cfg = {
    ranges: ['22:00-06:00'],
    seasons: { summer: ['11:00-17:00'], winter: ['13:00-15:00'] },
    full_offpeak_weekdays: [0],
  }
  const at = offpeakRangesResolver(cfg)

  it('un lundi coché est HC toute la journée, en hiver comme en été', () => {
    for (const d of [new Date(2027, 0, 18), new Date(2027, 6, 19)]) {
      expect(isOffpeakTime(12, 0, at(d))).toBe(true)
      expect(isOffpeakTime(3, 30, at(d))).toBe(true)
      expect(offpeakFraction(9, 0, 30, at(d))).toBe(1)
    }
  })

  it('un mardi non coché garde ses plages saisonnières', () => {
    expect(isOffpeakTime(12, 0, at(new Date(2027, 0, 19)))).toBe(false)
    expect(isOffpeakTime(14, 0, at(new Date(2027, 0, 19)))).toBe(true) // HC hiver 13h-15h
    expect(isOffpeakTime(23, 0, at(new Date(2027, 0, 19)))).toBe(false) // 23h : HP en hiver
  })
})

describe('jour entièrement HC et offre Tempo (MED-230)', () => {
  // 2027-01-18 est un lundi : la grille Tempo (22h-6h) ne change pas avec un jour coché
  it('ignoreSeasons laisse le lundi coché en 22h-6h', () => {
    const at = offpeakRangesResolver({ ranges: ['22:00-06:00'], full_offpeak_weekdays: [0] }, { ignoreSeasons: true })
    expect(isOffpeakTime(12, 0, at('2027-01-18'))).toBe(false)
    expect(isOffpeakTime(23, 0, at('2027-01-18'))).toBe(true)
  })

  it('sans plage, le lundi coché reste HC toute la journée', () => {
    const at = offpeakRangesResolver({ ranges: [], full_offpeak_weekdays: [0] })
    expect(isOffpeakTime(12, 0, at('2027-01-18'))).toBe(true)
    expect(isOffpeakTime(12, 0, at('2027-01-19'))).toBe(false)
  })

  // Revue Codex : sans aucune plage, les jours non cochés sont HP (comme les exports), pas le défaut 22h-6h
  it('sans plage, un jour non coché n\'est jamais HC, nuit comprise', () => {
    const at = offpeakRangesResolver({ ranges: [], full_offpeak_weekdays: [0] })
    expect(isOffpeakTime(23, 0, at('2027-01-19'))).toBe(false)
    expect(isOffpeakTime(3, 0, at('2027-01-19'))).toBe(false)
    expect(offpeakFraction(23, 0, 30, at('2027-01-19'))).toBe(0)
    expect(offpeakFraction(9, 0, 30, at('2027-01-18'))).toBe(1)
  })

  it('sans jour coché ni plage, le défaut 22h-6h reste inchangé', () => {
    const at = offpeakRangesResolver({ ranges: [] })
    expect(isOffpeakTime(23, 0, at('2027-01-19'))).toBe(true)
  })
})
