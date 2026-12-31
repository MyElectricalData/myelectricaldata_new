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

/** Dernier dimanche du mois à 01:00 UTC : les deux changements d'heure européens ont lieu à cet instant */
const lastSundayOneUtc = (year: number, month0: number): number => {
  const lastDay = new Date(Date.UTC(year, month0 + 1, 0, 1))
  return lastDay.getTime() - lastDay.getUTCDay() * 86_400_000
}

const isParisSummer = (instant: number): boolean => {
  const year = new Date(instant).getUTCFullYear()
  return instant >= lastSundayOneUtc(year, 2) && instant < lastSundayOneUtc(year, 9)
}

/**
 * Instant réel d'un relevé, avec la même règle que zenFlexClock : une chaîne sans fuseau est à l'heure de Paris,
 * pas à celle du navigateur (MED-319). `pass` : rang du relevé parmi ceux du même horodatage. Le jour du passage à
 * l'heure d'hiver, 02:xx est vécue deux fois : 0 = heure d'été, 1 = heure d'hiver ; sans effet les autres heures.
 * Heure d'été calculée sans Intl, trop lent pour un appel par relevé sur deux ans de courbe (MED-269).
 */
export function parisInstant(value: string, pass = 0): Date {
  const normalized = value.trim().replace(' ', 'T')
  if (/T.*(Z|[+-]\d{2}:?\d{2})$/i.test(normalized)) return new Date(normalized)
  const wallClock = Date.parse(`${normalized.includes('T') ? normalized : `${normalized}T00:00:00`}Z`)
  const summer = wallClock - 2 * 3_600_000
  const winter = wallClock - 3_600_000
  const isRepeated = isParisSummer(summer) && !isParisSummer(winter)
  return new Date(isParisSummer(summer) && !(isRepeated && pass > 0) ? summer : winter)
}

/** Carte date -> type de jour ; les types inconnus sont ignorés (le jour reste inconnu) */
export function buildZenFlexCalendar(days: ReadonlyArray<{ date: string; day_type: ZenFlexDayType | string }> | null | undefined): Map<string, ZenFlexDayType> {
  const map = new Map<string, ZenFlexDayType>()
  for (const day of days ?? []) {
    if (day?.date && DAY_TYPES.has(day.day_type)) map.set(day.date, day.day_type as ZenFlexDayType)
  }
  return map
}

/** Plafond de jours Sobriété par année civile (CGV EDF, annexe Option Flex, article 5-1) */
export const ZEN_FLEX_SOBRIETE_QUOTA = 20

/** Année civile d'un jour YYYY-MM-DD : EDF compte les jours Sobriété du 1er janvier au 31 décembre */
export function zenFlexYearKey(day: string): string {
  return day.slice(0, 4)
}

export interface ZenFlexDayBalance {
  /** null : un jour passé de l'année manque au calendrier, le compte serait faux */
  remaining: number | null
  /** Jours passés et jours déjà annoncés (aujourd'hui, demain) */
  used: number
  quota: number
}

/**
 * Jours Sobriété et Éco restants de l'année civile de `today` (YYYY-MM-DD, Paris), même règle que l'export
 * Home Assistant (services/edf_zen_flex.py). Un jour Bonus est un jour Éco. 20 jours Sobriété est un
 * maximum : le nombre de jours Éco restants est donc un minimum.
 */
export function zenFlexYearBalance(calendar: ReadonlyMap<string, ZenFlexDayType>, today: string): { sobriete: ZenFlexDayBalance; eco: ZenFlexDayBalance } {
  const year = Number(today.slice(0, 4))
  const dayNumber = (day: string) => Date.parse(`${day}T00:00:00Z`) / 86_400_000
  const daysInYear = dayNumber(`${year + 1}-01-01`) - dayNumber(`${year}-01-01`)
  const pastDays = dayNumber(today) - dayNumber(`${year}-01-01`)
  let knownPast = 0
  let known = 0
  let sobriete = 0
  for (const [day, type] of calendar) {
    if (zenFlexYearKey(day) !== String(year)) continue
    known++
    if (day < today) knownPast++
    if (type === 'SOBRIETE') sobriete++
  }
  const complete = knownPast === pastDays
  const toCome = daysInYear - pastDays - (known - knownPast)
  // En fin d'année, il ne peut pas rester plus de jours Sobriété que de jours à venir
  const sobrieteRemaining = Math.min(Math.max(ZEN_FLEX_SOBRIETE_QUOTA - sobriete, 0), toCome)
  return {
    sobriete: { remaining: complete ? sobrieteRemaining : null, used: sobriete, quota: ZEN_FLEX_SOBRIETE_QUOTA },
    eco: { remaining: complete ? toCome - sobrieteRemaining : null, used: known - sobriete, quota: daysInYear - ZEN_FLEX_SOBRIETE_QUOTA },
  }
}

/** Nombre de jours Éco, Sobriété et Bonus par année civile */
export function countZenFlexDaysByYear(days: ReadonlyArray<{ date: string; day_type: string }>): Map<string, Record<ZenFlexDayType, number>> {
  const years = new Map<string, Record<ZenFlexDayType, number>>()
  for (const day of days) {
    if (!DAY_TYPES.has(day.day_type)) continue
    const key = zenFlexYearKey(day.date)
    const counts = years.get(key) ?? { ECO: 0, SOBRIETE: 0, BONUS: 0 }
    counts[day.day_type as ZenFlexDayType]++
    years.set(key, counts)
  }
  return years
}
