import { describe, expect, it } from 'vitest'
import { isOffpeakTime, offpeakFraction } from '@/utils/offpeakHours'
import { ZEN_FLEX_OFFPEAK_RANGES, isZenFlexOffer, zenFlexClock, getZenFlexSeasons, getZenFlexDayPrices, zenFlexDateKey, parisInstant, buildZenFlexCalendar, zenFlexYearBalance, countZenFlexDaysByYear } from '@/utils/zenFlex'
import type { ZenFlexDayType } from '@/utils/zenFlex'

const offer = { offer_type: 'SEASONAL', name: 'Zen Week-End - Option Flex', hc_price_winter: 0.2142, hp_price_winter: 0.7467, hc_price_summer: 0.1595, hp_price_summer: 0.2142 }
const reversed = { ...offer, hc_price_winter: 0.1595, hp_price_winter: 0.2142, hc_price_summer: 0.2142, hp_price_summer: 0.7467 }

describe('Zen Flex', () => {
  it('reconnaît le type et le nom de production sans tenir compte de la casse', () => {
    expect(isZenFlexOffer({ offer_type: '  zen_flex  ' })).toBe(true)
    expect(isZenFlexOffer({ offer_type: 'SEASONAL', name: 'Zen Week-End - Option Flex' })).toBe(true)
    expect(isZenFlexOffer({ name: 'offre OPTION FLEX' })).toBe(true)
    expect(isZenFlexOffer({ offer_type: 'SEASONAL', name: 'Offre saisonnière' })).toBe(false)
    expect(isZenFlexOffer(null)).toBe(false)
    expect(isZenFlexOffer(undefined)).toBe(false)
  })

  it('déduit les saisons du prix HP, y compris les chaînes décimales', () => {
    expect(getZenFlexSeasons(offer)).toEqual({ eco: 'summer', sobriete: 'winter' })
    expect(getZenFlexSeasons({ ...reversed, hp_price_summer: '0.7467', hp_price_winter: '0.2142' })).toEqual({ eco: 'winter', sobriete: 'summer' })
  })

  it.each([{ }, { hp_price_winter: 0, hp_price_summer: 0.2 }, { hp_price_winter: 0.2, hp_price_summer: 0 }, { hp_price_winter: 0.2, hp_price_summer: 0.2 }])('utilise la convention si les HP sont absents, nuls ou égaux : %o', (prices) => {
    expect(getZenFlexSeasons(prices)).toEqual({ eco: 'summer', sobriete: 'winter' })
  })

  it.each([offer, reversed, { ...offer, hc_price_winter: '0.2142', hp_price_winter: '0.7467', hc_price_summer: '0.1595', hp_price_summer: '0.2142' }])('applique les prix selon le jour : %o', (prices) => {
    expect(getZenFlexDayPrices(prices, 'ECO')).toEqual({ hcPrice: 0.1595, hpPrice: 0.2142, known: true })
    expect(getZenFlexDayPrices(prices, 'BONUS')).toEqual({ hcPrice: 0.1595, hpPrice: 0.2142, known: true })
    expect(getZenFlexDayPrices(prices, 'SOBRIETE')).toEqual({ hcPrice: 0.2142, hpPrice: 0.7467, known: true })
    expect(getZenFlexDayPrices(prices, null)).toEqual({ hcPrice: 0.1595, hpPrice: 0.2142, known: false })
    expect(getZenFlexDayPrices(prices, undefined)).toEqual({ hcPrice: 0.1595, hpPrice: 0.2142, known: false })
  })

  it('applique la grille fixe EDF et répartit un créneau à cheval sur 13 h', () => {
    expect(ZEN_FLEX_OFFPEAK_RANGES).toEqual([{ startHour: 13, startMin: 0, endHour: 18, endMin: 0 }, { startHour: 20, startMin: 0, endHour: 8, endMin: 0 }])
    for (const [hour, minute, expected] of [[7, 0, true], [8, 0, false], [12, 59, false], [13, 0, true], [17, 59, true], [18, 0, false], [19, 59, false], [20, 0, true], [23, 30, true]] as const) {
      expect(isOffpeakTime(hour, minute, ZEN_FLEX_OFFPEAK_RANGES)).toBe(expected)
    }
    expect(offpeakFraction(12, 45, 30, ZEN_FLEX_OFFPEAK_RANGES)).toBe(0.5)
  })

  it('retient la date civile des chaînes et le jour de Paris pour les instants UTC', () => {
    expect(zenFlexDateKey('2026-12-05T00:30:00')).toBe('2026-12-05')
    expect(zenFlexDateKey('2026-12-05 00:30:00')).toBe('2026-12-05')
    expect(zenFlexDateKey(new Date('2026-12-04T23:30:00Z'))).toBe('2026-12-05')
    expect(zenFlexDateKey(new Date('2026-07-04T22:30:00Z'))).toBe('2026-07-05')
    expect(zenFlexDateKey(new Date('2026-12-04T22:30:00Z'))).toBe('2026-12-04')
  })

  it("lit l'heure de Paris, pas celle du navigateur", () => {
    // sans fuseau : déjà à l'heure de Paris, lue telle quelle
    expect(zenFlexClock('2026-12-05 12:30:00')).toEqual({ hour: 12, minute: 30 })
    expect(zenFlexClock('2026-03-29T02:30:00')).toEqual({ hour: 2, minute: 30 })
    // instants : convertis (UTC+1 en hiver, UTC+2 en été)
    expect(zenFlexClock('2026-12-05T12:30:00Z')).toEqual({ hour: 13, minute: 30 })
    expect(zenFlexClock('2026-07-05T12:30:00+00:00')).toEqual({ hour: 14, minute: 30 })
    expect(zenFlexClock('2026-12-05T23:30:00Z')).toEqual({ hour: 0, minute: 30 })
  })

  it('construit le calendrier en ignorant les types inconnus', () => {
    expect(buildZenFlexCalendar([{ date: '2026-12-01', day_type: 'ECO' }, { date: '2026-12-02', day_type: 'SOBRIETE' }, { date: '2026-12-03', day_type: 'BONUS' }, { date: '2026-12-04', day_type: 'AUTRE' as ZenFlexDayType }])).toEqual(new Map([['2026-12-01', 'ECO'], ['2026-12-02', 'SOBRIETE'], ['2026-12-03', 'BONUS']]))
  })
})

describe('Zen Flex : année civile', () => {
  it('compte les jours par type et par année civile, sans les types inconnus', () => {
    const counts = countZenFlexDaysByYear([
      { date: '2025-11-01', day_type: 'ECO' },
      { date: '2025-12-31', day_type: 'SOBRIETE' },
      { date: '2026-01-01', day_type: 'BONUS' },
      { date: '2026-01-04', day_type: 'AUTRE' },
    ])
    expect(counts.get('2025')).toEqual({ ECO: 1, SOBRIETE: 1, BONUS: 0 })
    expect(counts.get('2026')).toEqual({ ECO: 0, SOBRIETE: 0, BONUS: 1 })
  })

  /** Calendrier du 1er janvier à `until` inclus, Éco sauf jours donnés */
  const fullYear = (until: string, special: Record<string, ZenFlexDayType> = {}) => {
    const calendar = new Map<string, ZenFlexDayType>()
    for (let t = Date.parse(`${until.slice(0, 4)}-01-01T00:00:00Z`); t <= Date.parse(`${until}T00:00:00Z`); t += 86_400_000) {
      const day = new Date(t).toISOString().slice(0, 10)
      calendar.set(day, special[day] ?? 'ECO')
    }
    return calendar
  }
  const remaining = (calendar: Map<string, ZenFlexDayType>, today: string) => {
    const { sobriete, eco } = zenFlexYearBalance(calendar, today)
    return [sobriete.remaining, eco.remaining]
  }

  it('déduit les jours passés et annoncés, Bonus compté en Éco', () => {
    const calendar = fullYear('2025-04-17', { '2025-01-06': 'SOBRIETE', '2025-04-17': 'SOBRIETE', '2025-03-18': 'BONUS' })
    calendar.set('2024-12-30', 'SOBRIETE') // autre année civile
    expect(remaining(calendar, '2025-04-16')).toEqual([18, 365 - 107 - 18])
    expect(zenFlexYearBalance(calendar, '2025-04-16').eco).toMatchObject({ used: 105, quota: 345 })
  })

  it('repart à 20 le 1er janvier, avec 346 jours Éco une année bissextile', () => {
    expect(remaining(new Map(), '2027-01-01')).toEqual([20, 345])
    expect(remaining(new Map(), '2028-01-01')).toEqual([20, 346])
  })

  it("ne dépasse pas les jours à venir en fin d'année", () => {
    expect(remaining(fullYear('2025-12-16'), '2025-12-15')).toEqual([15, 0])
  })

  it('reste inconnu si un jour passé manque au calendrier', () => {
    const calendar = fullYear('2025-04-16')
    calendar.delete('2025-02-03')
    expect(remaining(calendar, '2025-04-16')).toEqual([null, null])
  })
})

describe('parisInstant : instant réel d un relevé sans fuseau (MED-319)', () => {
  it('redonne le jour et l heure du relevé, à chaque heure des jours de changement d heure de 2015 à 2035', () => {
    for (let year = 2015; year <= 2035; year++) {
      for (const month of ['03', '10']) {
        for (let day = 24; day <= 31; day++) {
          for (let hour = 0; hour < 24; hour++) {
            const lu = `${year}-${month}-${day}T${String(hour).padStart(2, '0')}:30:00`
            const instants = [0, 1].map(pass => parisInstant(lu, pass).toISOString())
            // Heure sautée de mars : aucun instant ne la porte, Enedis n'en envoie pas
            if (month === '03' && hour === 2 && zenFlexClock(instants[0]).hour !== 2) continue
            instants.forEach(instant => {
              expect(`${zenFlexDateKey(instant)} ${zenFlexClock(instant).hour}`).toBe(`${lu.slice(0, 10)} ${hour}`)
            })
          }
        }
      }
    }
  })

  it('heure répétée d octobre : une heure entre les deux passages, aucun effet sur une heure ordinaire', () => {
    expect(parisInstant('2026-10-25T02:30:00', 0).toISOString()).toBe('2026-10-25T00:30:00.000Z')
    expect(parisInstant('2026-10-25 02:30:00', 1).toISOString()).toBe('2026-10-25T01:30:00.000Z')
    expect(parisInstant('2026-10-25T03:00:00', 1)).toEqual(parisInstant('2026-10-25T03:00:00'))
    expect(parisInstant('2026-10-25T01:30:00', 1)).toEqual(parisInstant('2026-10-25T01:30:00'))
  })

  it('heure sautée de mars : comme un navigateur à Paris, une heure plus tard', () => {
    expect(parisInstant('2026-03-29T02:30:00').toISOString()).toBe('2026-03-29T01:30:00.000Z')
  })

  it('date seule : minuit à Paris ; date avec fuseau : l instant tel quel', () => {
    expect(parisInstant('2026-07-15').toISOString()).toBe('2026-07-14T22:00:00.000Z')
    expect(parisInstant('2026-07-15T00:00:00+02:00').toISOString()).toBe('2026-07-14T22:00:00.000Z')
    expect(parisInstant('2026-07-14T22:00:00Z', 1).toISOString()).toBe('2026-07-14T22:00:00.000Z')
  })
})
