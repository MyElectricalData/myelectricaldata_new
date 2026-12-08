import { describe, expect, it } from 'vitest'
import { isOffpeakTime, offpeakFraction } from '@/utils/offpeakHours'
import { ZEN_FLEX_OFFPEAK_RANGES, isZenFlexOffer, zenFlexClock, getZenFlexSeasons, getZenFlexDayPrices, zenFlexDateKey, buildZenFlexCalendar, zenFlexSeasonKey, countZenFlexDaysBySeason } from '@/utils/zenFlex'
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

describe('Zen Flex : saisons du calendrier', () => {
  it('fait commencer la saison le 1er novembre', () => {
    expect(zenFlexSeasonKey('2023-11-01')).toBe('2023/2024')
    expect(zenFlexSeasonKey('2024-10-31')).toBe('2023/2024')
    expect(zenFlexSeasonKey('2024-11-01')).toBe('2024/2025')
    expect(zenFlexSeasonKey('2026-12-05')).toBe('2026/2027')
  })

  it('compte les jours par type et par saison, sans les types inconnus', () => {
    const counts = countZenFlexDaysBySeason([
      { date: '2025-10-31', day_type: 'ECO' },
      { date: '2025-11-01', day_type: 'ECO' },
      { date: '2025-12-02', day_type: 'SOBRIETE' },
      { date: '2026-01-03', day_type: 'BONUS' },
      { date: '2026-01-04', day_type: 'AUTRE' },
    ])
    expect(counts.get('2024/2025')).toEqual({ ECO: 1, SOBRIETE: 0, BONUS: 0 })
    expect(counts.get('2025/2026')).toEqual({ ECO: 1, SOBRIETE: 1, BONUS: 1 })
  })
})
