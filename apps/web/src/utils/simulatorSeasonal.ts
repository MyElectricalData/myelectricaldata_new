/**
 * Règle des offres saisonnières (saison, heures creuses et jours de pointe d'Enercoop), partagée par le
 * simulateur (computeSeasonalCost, MED-303) et la page Euro (useConsumptionEuroCalcs, MED-304).
 */
import type { ConsumptionPoint } from './simulatorReadings'
import { isFrenchHoliday } from './frenchHolidays'
import { isOffpeakTime, seasonOf, type OffpeakRange } from './offpeakHours'
import { selectEjpPeakDays, type TempoColor } from './simulatorCalendar'
import type { OffpeakShareOf } from './simulatorOffpeak'
import { isZenFlexOffer } from './zenFlex'

/** Nombre maximal de jours de pointe par saison de l'option Pointe Mobile d'Enercoop (« jusqu'à 15 jours par an »). */
export const ENERCOOP_PEAK_DAYS_PER_SEASON = 15

export interface SeasonalOffer {
  name: string
  offer_type?: string | null
  hc_price_winter?: number | null
  hp_price_winter?: number | null
  hc_price_summer?: number | null
  hp_price_summer?: number | null
  peak_day_price?: number | null
}

export interface SeasonalContext {
  /** Nom du fournisseur de l'offre, undefined si inconnu */
  providerName: string | null | undefined
  /** Part de chaque relevé en heures creuses du compteur (meterOffpeakShare) */
  offpeakShareOf: OffpeakShareOf
  colorOf: (day: string) => TempoColor | undefined
  /**
   * Jours du calendrier Tempo chargé, dès l'ouverture de la saison (seasonColorsFetchStart) : le quota de jours
   * de pointe compte aussi ceux d'avant la période et ceux sans relevé. Absent : les seuls jours relevés.
   */
  calendarDays?: Iterable<string>
}

export interface SeasonalCost {
  hcWinterKwh: number
  hpWinterKwh: number
  hcSummerKwh: number
  hpSummerKwh: number
  peakDayKwh: number
  /** Jours de pointe retenus et relevés pour l'option Pointe Mobile d'Enercoop, null pour les autres offres */
  enercoopPeakDays: number | null
  /** Offre chiffrée avec les heures creuses d'Enercoop, et non celles du compteur */
  isEnercoopTwoSeasons: boolean
  winterCost: number
  summerCost: number
  peakDayCost: number
  energyCost: number
}

/** Indique si le relevé tombe un samedi ou un dimanche. */
export function isWeekend(dateString: string): boolean {
  const date = new Date(dateString)
  const dayOfWeek = date.getDay()
  return dayOfWeek === 0 || dayOfWeek === 6
}

/** Minuscules, sans accent, espace ni ponctuation : « Flexi WATT - 2 saisons » donne « flexiwatt2saisons ». */
function normalizeLabel(label: string | null | undefined): string {
  return (label ?? '').normalize('NFD').toLowerCase().replace(/[^a-z0-9]/g, '')
}

/**
 * Offre « 2 saisons » d'Enercoop, avec ou sans option Pointe Mobile : le libellé FlexiWatt 2 saisons sous ses
 * diverses graphies, ou toute autre offre SEASONAL du fournisseur Enercoop, car le nom publié a déjà changé
 * (« Flexi WATT - 2 saisons », « FlexiWatt 2 saisons ») : ne pas revenir à une comparaison exacte.
 * Exception : « 2 saisons HP/HC », offre fermée distincte, à laquelle l'annexe tarifaire n'applique pas ces
 * horaires. Elle garde les heures creuses du compteur.
 */
export function isEnercoopTwoSeasonsOffer(
  offer: Pick<SeasonalOffer, 'name' | 'offer_type'>,
  providerName: string | null | undefined,
): boolean {
  if (offer.offer_type !== 'SEASONAL' || isZenFlexOffer(offer)) return false
  const name = normalizeLabel(offer.name)
  if (name.includes('flexiwatt2saison')) return true
  return normalizeLabel(providerName).includes('enercoop') && !name.includes('hphc')
}

/** Week-end ou jour férié national, entièrement en heures creuses chez Enercoop. */
function isEnercoopFullOffpeakDay(day: string): boolean {
  const weekday = new Date(`${day}T00:00:00Z`).getUTCDay()
  return weekday === 0 || weekday === 6 || isFrenchHoliday(day)
}

const ENERCOOP_FULL_DAY: OffpeakRange[] = [{ startHour: 0, startMin: 0, endHour: 24, endMin: 0 }]
const ENERCOOP_WINTER: OffpeakRange[] = [
  { startHour: 0, startMin: 0, endHour: 7, endMin: 0 },
  { startHour: 13, startMin: 0, endHour: 16, endMin: 0 },
]
const ENERCOOP_SUMMER: OffpeakRange[] = [{ startHour: 11, startMin: 0, endHour: 17, endMin: 0 }]

/**
 * Heures creuses d'Enercoop un jour donné (YYYY-MM-DD, jour de Paris) : 0h-7h et 13h-16h l'hiver, 11h-17h
 * l'été, week-ends et jours fériés entiers.
 */
export function enercoopOffpeakRanges(day: string): OffpeakRange[] {
  if (isEnercoopFullOffpeakDay(day)) return ENERCOOP_FULL_DAY
  return seasonOf(day) === 'winter' ? ENERCOOP_WINTER : ENERCOOP_SUMMER
}

/** Offre à prix de jour de pointe : son coût dépend des couleurs Tempo. */
export function hasPeakDayPrice(offer: Pick<SeasonalOffer, 'peak_day_price'>): boolean {
  return offer.peak_day_price !== null && offer.peak_day_price !== undefined && offer.peak_day_price > 0
}

/**
 * Jours de pointe d'une offre saisonnière parmi les jours donnés : aucun sans prix de pointe ; pour Enercoop, les
 * 15 premiers jours rouges Tempo de chaque saison ; tous les jours rouges pour les autres offres.
 */
export function seasonalPeakDays(
  offer: Pick<SeasonalOffer, 'peak_day_price'>,
  isEnercoop: boolean,
  days: Iterable<string>,
  colorOf: (day: string) => TempoColor | undefined,
): Set<string> {
  if (!hasPeakDayPrice(offer)) return new Set()
  if (isEnercoop) return selectEjpPeakDays(days, colorOf, ENERCOOP_PEAK_DAYS_PER_SEASON)
  return new Set(Array.from(days).filter(day => colorOf(day) === 'RED'))
}

/** Un jour de pointe, prix de pointe aux seules heures pleines pour Enercoop, au jour entier sinon. */
function isPeakPriced(isEnercoop: boolean, isPeakDay: boolean, isOffpeak: boolean): boolean {
  return isPeakDay && !(isEnercoop && isOffpeak)
}

/** Prix HC et HP (€/kWh) d'une offre saisonnière un jour donné (YYYY-MM-DD, jour de Paris). */
export function seasonalDayPrices(
  offer: SeasonalOffer,
  day: string,
  { isEnercoop, isPeakDay }: { isEnercoop: boolean; isPeakDay: boolean },
): { hcPrice: number; hpPrice: number } {
  const isWinter = seasonOf(day) === 'winter'
  const peakPrice = offer.peak_day_price ?? 0
  const hcPrice = (isWinter ? offer.hc_price_winter : offer.hc_price_summer) ?? 0
  const hpPrice = (isWinter ? offer.hp_price_winter : offer.hp_price_summer) ?? 0
  return {
    hcPrice: isPeakPriced(isEnercoop, isPeakDay, true) ? peakPrice : hcPrice,
    hpPrice: isPeakPriced(isEnercoop, isPeakDay, false) ? peakPrice : hpPrice,
  }
}

/** Libellé de la consommation au prix de pointe : heures pleines seules pour Enercoop, jour entier sinon. */
export function peakDayLabel(breakdown: { enercoopPeakDays?: number | null } | null | undefined): string {
  const days = breakdown?.enercoopPeakDays
  if (days === null || days === undefined) return 'Jours de pointe'
  return `Jours de pointe, heures pleines (${days} j)`
}

/**
 * Coût de l'énergie d'une offre saisonnière. Les jours rouges du calendrier Tempo servent de jours de
 * pointe, au jour civil : tous et en entier en général ; pour Enercoop, les 15 premiers de chaque saison
 * et leurs seules heures pleines (le fournisseur ne publie pas ses jours).
 */
export function computeSeasonalCost(
  points: readonly ConsumptionPoint[],
  offer: SeasonalOffer,
  context: SeasonalContext,
): SeasonalCost {
  let hcWinterKwh = 0
  let hpWinterKwh = 0
  let hcSummerKwh = 0
  let hpSummerKwh = 0
  let peakDayKwh = 0

  const hasPeakDayPricing = hasPeakDayPrice(offer)

  const isEnercoop = isEnercoopTwoSeasonsOffer(offer, context.providerName)
  const readingDays = new Set(points.map(point => point.dateOnly))
  const peakDays = seasonalPeakDays(offer, isEnercoop, [...(context.calendarDays ?? []), ...readingDays], context.colorOf)

  points.forEach((item) => {
    const kwh = item.value / 1000
    const isPeakDay = peakDays.has(item.dateOnly)
    // Jour de pointe au prix de pointe en entier (hors Enercoop) : aucun partage HC / HP
    if (isPeakDay && !isEnercoop) {
      peakDayKwh += kwh
      return
    }
    const offpeakShare = isEnercoop
      ? Number(isOffpeakTime(item.hour || 0, 0, enercoopOffpeakRanges(item.dateOnly)))
      : context.offpeakShareOf(item)
    const hcKwh = kwh * offpeakShare
    const hpKwh = kwh - hcKwh
    const itemIsWinter = seasonOf(item.dateOnly) === 'winter'
    if (itemIsWinter) hcWinterKwh += hcKwh
    else hcSummerKwh += hcKwh
    if (isPeakPriced(isEnercoop, isPeakDay, false)) peakDayKwh += hpKwh
    else if (itemIsWinter) hpWinterKwh += hpKwh
    else hpSummerKwh += hpKwh
  })

  const winterCost = (hcWinterKwh * (offer.hc_price_winter ?? 0)) + (hpWinterKwh * (offer.hp_price_winter ?? 0))
  const summerCost = (hcSummerKwh * (offer.hc_price_summer || 0)) + (hpSummerKwh * (offer.hp_price_summer || 0))
  const peakDayCost = hasPeakDayPricing ? (peakDayKwh * offer.peak_day_price!) : 0
  const energyCost = winterCost + summerCost + peakDayCost
  return {
    hcWinterKwh, hpWinterKwh, hcSummerKwh, hpSummerKwh, peakDayKwh,
    enercoopPeakDays: isEnercoop && hasPeakDayPricing ? [...peakDays].filter(day => readingDays.has(day)).length : null,
    isEnercoopTwoSeasons: isEnercoop,
    winterCost, summerCost, peakDayCost, energyCost,
  }
}
