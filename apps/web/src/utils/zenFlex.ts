// EDF Zen Week-End Option Flex (MED-33), aligné sur le back-end (services/exporters/tariff.py) :
// - offre Zen Flex = type ZEN_FLEX ou nom contenant « Option Flex » (les offres de prod sont SEASONAL) ;
// - convention : *_summer = Éco, *_winter = Sobriété, mais le calcul tranche par « HP le plus cher = Sobriété » ;
// - jour Sobriété au prix Sobriété, jours Éco et Bonus au prix Éco, jour absent du calendrier au prix Éco (signalé) ;
// - heures creuses fixées par EDF (13h-18h et 20h-8h), pas celles du contrat Enedis.
import type { OffpeakRange } from './offpeakHours'

export type ZenFlexDayType = 'ECO' | 'SOBRIETE' | 'BONUS'

export interface ZenFlexDay {
  date: string
  day_type: ZenFlexDayType
  updated_at?: string | null
}

type Price = number | string | null | undefined

export interface ZenFlexPrices {
  hc_price_winter?: Price
  hp_price_winter?: Price
  hc_price_summer?: Price
  hp_price_summer?: Price
}

/** Grille HC d'EDF pour l'Option Flex : 17 h creuses par jour, tous les jours */
export const ZEN_FLEX_OFFPEAK_RANGES: OffpeakRange[] = [
  { startHour: 13, startMin: 0, endHour: 18, endMin: 0 },
  { startHour: 20, startMin: 0, endHour: 8, endMin: 0 },
]

const DAY_TYPES: ReadonlySet<string> = new Set<ZenFlexDayType>(['ECO', 'SOBRIETE', 'BONUS'])

const toNumber = (price: Price): number => {
  if (price === null || price === undefined || price === '') return 0
  const value = typeof price === 'string' ? parseFloat(price) : price
  return Number.isFinite(value) ? value : 0
}

export function isZenFlexOffer(offer: { offer_type?: string | null; name?: string | null } | null | undefined): boolean {
  if (!offer) return false
  return (offer.offer_type ?? '').trim().toUpperCase() === 'ZEN_FLEX' || (offer.name ?? '').toUpperCase().includes('OPTION FLEX')
}

/**
 * Saison des prix Éco et Sobriété : le HP le plus cher est la Sobriété. HP absents, nuls ou égaux :
 * convention de la prod (summer = Éco, winter = Sobriété).
 */
export function getZenFlexSeasons(offer: ZenFlexPrices): { eco: 'summer' | 'winter'; sobriete: 'summer' | 'winter' } {
  const hpSummer = toNumber(offer.hp_price_summer)
  const hpWinter = toNumber(offer.hp_price_winter)
  if (hpSummer > 0 && hpWinter > 0 && hpSummer > hpWinter) return { eco: 'winter', sobriete: 'summer' }
  return { eco: 'summer', sobriete: 'winter' }
}

/** Prix HC et HP d'un jour ; `known` = false quand le jour est absent du calendrier (facturé en Éco) */
export function getZenFlexDayPrices(
  offer: ZenFlexPrices,
  dayType: ZenFlexDayType | null | undefined,
): { hcPrice: number; hpPrice: number; known: boolean } {
  const seasons = getZenFlexSeasons(offer)
  const season = dayType === 'SOBRIETE' ? seasons.sobriete : seasons.eco
  return {
    hcPrice: toNumber(season === 'summer' ? offer.hc_price_summer : offer.hc_price_winter),
    hpPrice: toNumber(season === 'summer' ? offer.hp_price_summer : offer.hp_price_winter),
    known: dayType === 'ECO' || dayType === 'SOBRIETE' || dayType === 'BONUS',
  }
}

// Formateurs réutilisés : en construire un par relevé coûte cher sur deux ans de demi-heures (MED-269)
const PARIS_DATE_FORMAT = new Intl.DateTimeFormat('en-CA', { timeZone: 'Europe/Paris', year: 'numeric', month: '2-digit', day: '2-digit' })
const PARIS_CLOCK_FORMAT = new Intl.DateTimeFormat('en-GB', { timeZone: 'Europe/Paris', hour: '2-digit', minute: '2-digit', hourCycle: 'h23' })

/**
 * Jour civil de Paris (YYYY-MM-DD) d'un relevé. Une chaîne sans fuseau (format des relevés Enedis) est déjà
 * en heure locale de Paris : sa date est gardée telle quelle. Un instant (Date, chaîne en Z ou avec décalage)
 * est converti en heure de Paris.
 */
export function zenFlexDateKey(value: string | Date): string {
  if (typeof value === 'string') {
    const normalized = value.trim().replace(' ', 'T')
    if (!/(Z|[+-]\d{2}:?\d{2})$/i.test(normalized) && /^\d{4}-\d{2}-\d{2}/.test(normalized)) {
      return normalized.slice(0, 10)
    }
    return zenFlexDateKey(new Date(normalized))
  }
  // en-CA rend YYYY-MM-DD
  return PARIS_DATE_FORMAT.format(value)
}

/**
 * Heure et minute de Paris d'un relevé, avec la même règle que zenFlexDateKey : une chaîne sans fuseau est déjà
 * à l'heure de Paris (lue telle quelle, sans passer par le fuseau du navigateur), un instant est converti.
 */
export function zenFlexClock(value: string): { hour: number; minute: number } {
  const normalized = value.trim().replace(' ', 'T')
  const naive = !/(Z|[+-]\d{2}:?\d{2})$/i.test(normalized)
  const literal = normalized.match(/T(\d{2}):(\d{2})/)
  if (naive && literal) return { hour: parseInt(literal[1], 10), minute: parseInt(literal[2], 10) }
  const parts = PARIS_CLOCK_FORMAT.formatToParts(new Date(normalized))
  const get = (type: string) => parseInt(parts.find((p) => p.type === type)?.value ?? '0', 10)
  return { hour: get('hour'), minute: get('minute') }
}

/** Carte date -> type de jour ; les types inconnus sont ignorés (le jour reste inconnu) */
export function buildZenFlexCalendar(days: ReadonlyArray<{ date: string; day_type: ZenFlexDayType | string }> | null | undefined): Map<string, ZenFlexDayType> {
  const map = new Map<string, ZenFlexDayType>()
  for (const day of days ?? []) {
    if (day?.date && DAY_TYPES.has(day.day_type)) map.set(day.date, day.day_type as ZenFlexDayType)
  }
  return map
}

/**
 * Saison Zen Flex d'un jour YYYY-MM-DD : du 1er novembre au 31 octobre (l'offre démarre le 01/11/2023,
 * les jours Sobriété tombent en hiver). Clé « 2025/2026 » pour un jour entre le 01/11/2025 et le 31/10/2026.
 */
export function zenFlexSeasonKey(day: string): string {
  const [year, month] = day.split('-').map(Number)
  const start = month >= 11 ? year : year - 1
  return `${start}/${start + 1}`
}

/** Nombre de jours Éco, Sobriété et Bonus par saison */
export function countZenFlexDaysBySeason(days: ReadonlyArray<{ date: string; day_type: string }>): Map<string, Record<ZenFlexDayType, number>> {
  const seasons = new Map<string, Record<ZenFlexDayType, number>>()
  for (const day of days) {
    if (!DAY_TYPES.has(day.day_type)) continue
    const key = zenFlexSeasonKey(day.date)
    const counts = seasons.get(key) ?? { ECO: 0, SOBRIETE: 0, BONUS: 0 }
    counts[day.day_type as ZenFlexDayType]++
    seasons.set(key, counts)
  }
  return seasons
}
