/**
 * Répartition des relevés et coût de l'énergie des offres saisonnières du simulateur (MED-303).
 */
import type { ConsumptionPoint } from './simulatorReadings'
import { isFrenchHoliday } from './frenchHolidays'
import { isOffpeakHourInConfig, type OffpeakConfig } from './offpeakHours'
import { selectEjpPeakDays, type TempoColor } from './simulatorCalendar'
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
  /** Heures creuses du compteur au jour du relevé (offpeakConfigResolver) */
  offpeakConfigAt: (day: string) => OffpeakConfig | undefined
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

/** Saison hiver, de novembre à mars inclus. */
function isWinterSeason(dateString: string): boolean {
  const date = new Date(dateString)
  const month = date.getMonth()
  return month >= 10 || month <= 2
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

/** Heures creuses d'Enercoop : 0h-7h et 13h-16h l'hiver, 11h-17h l'été, week-ends et jours fériés entiers. */
function isEnercoopOffpeak(day: string, hour: number, isWinter: boolean): boolean {
  if (isEnercoopFullOffpeakDay(day)) return true
  return isWinter ? hour < 7 || (hour >= 13 && hour < 16) : hour >= 11 && hour < 17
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

  const hasPeakDayPricing = offer.peak_day_price !== null && offer.peak_day_price !== undefined && offer.peak_day_price > 0

  const isEnercoop = isEnercoopTwoSeasonsOffer(offer, context.providerName)
  const readingDays = new Set(points.map(point => point.dateOnly))
  const enercoopPeakDays = isEnercoop && hasPeakDayPricing
    ? selectEjpPeakDays([...(context.calendarDays ?? []), ...readingDays], context.colorOf, ENERCOOP_PEAK_DAYS_PER_SEASON)
    : null

  points.forEach((item) => {
    const hour = item.hour || 0
    const kwh = item.value / 1000
    const itemIsWinter = isWinterSeason(item.date)
    const isOffpeak = isEnercoop
      ? isEnercoopOffpeak(item.dateOnly, hour, itemIsWinter)
      : isOffpeakHourInConfig(hour, context.offpeakConfigAt(item.dateOnly))
    const isPeak = enercoopPeakDays
      ? enercoopPeakDays.has(item.dateOnly) && !isOffpeak
      : hasPeakDayPricing && context.colorOf(item.dateOnly) === 'RED'

    if (isPeak) {
      peakDayKwh += kwh
    } else {
      if (isOffpeak) {
        if (itemIsWinter) {
          hcWinterKwh += kwh
        } else {
          hcSummerKwh += kwh
        }
      } else {
        if (itemIsWinter) {
          hpWinterKwh += kwh
        } else {
          hpSummerKwh += kwh
        }
      }
    }
  })

  const winterCost = (hcWinterKwh * (offer.hc_price_winter ?? 0)) + (hpWinterKwh * (offer.hp_price_winter ?? 0))
  const summerCost = (hcSummerKwh * (offer.hc_price_summer || 0)) + (hpSummerKwh * (offer.hp_price_summer || 0))
  const peakDayCost = hasPeakDayPricing ? (peakDayKwh * offer.peak_day_price!) : 0
  const energyCost = winterCost + summerCost + peakDayCost
  return {
    hcWinterKwh, hpWinterKwh, hcSummerKwh, hpSummerKwh, peakDayKwh,
    enercoopPeakDays: enercoopPeakDays && [...enercoopPeakDays].filter(day => readingDays.has(day)).length, isEnercoopTwoSeasons: isEnercoop,
    winterCost, summerCost, peakDayCost, energyCost,
  }
}
