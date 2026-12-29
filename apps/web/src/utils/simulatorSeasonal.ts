/**
 * Répartition des relevés et coût de l'énergie des offres saisonnières du simulateur (MED-303).
 */
import type { ConsumptionPoint } from './simulatorReadings'
import type { TempoColor } from './simulatorCalendar'
import { isOffpeakHourInConfig, type OffpeakConfig } from './offpeakHours'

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
}

export interface SeasonalCost {
  hcWinterKwh: number
  hpWinterKwh: number
  hcSummerKwh: number
  hpSummerKwh: number
  peakDayKwh: number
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

/** Grille horaire des offres Enercoop reconnues par leur libellé. */
function getEnerocoopOffpeakHours(offerName: string, hour: number, isWeekendOrHoliday: boolean, isWinter: boolean): boolean {
  // Flexi Watt nuit & week-end: 23h-6h en semaine, tout le week-end/jours fériés
  if (offerName.includes('nuit & weekend') || offerName.includes('nuit & week-end')) {
    if (isWeekendOrHoliday) return true
    return hour >= 23 || hour < 6
  }

  // Flexi Watt 2 saisons (et option Jours de pointe):
  // Hiver: 0h-7h et 13h-16h en semaine, tout le week-end/jours fériés
  // Été: 11h-17h en semaine, tout le week-end/jours fériés
  if (offerName.includes('2 saisons') || offerName.includes('Pointe')) {
    if (isWeekendOrHoliday) return true

    if (isWinter) {
      // Hiver: minuit-7h et 13h-16h
      return (hour >= 0 && hour < 7) || (hour >= 13 && hour < 16)
    } else {
      // Été: 11h-17h
      return hour >= 11 && hour < 17
    }
  }

  return false
}

/** Les jours rouges du calendrier Tempo servent de jours de pointe au jour civil. */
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

  const isEnerocoopSpecialOffer = offer.name.includes('Flexi WATT') &&
    (offer.name.includes('nuit & weekend') || offer.name.includes('2 saisons') || offer.name.includes('Pointe'))

  points.forEach((item) => {
    const hour = item.hour || 0
    const kwh = item.value / 1000
    const itemIsWinter = isWinterSeason(item.date)
    const tempoColor = context.colorOf(item.dateOnly)
    const isRedDay = tempoColor === 'RED'
    const itemIsWeekend = isWeekend(item.date)

    if (hasPeakDayPricing && isRedDay) {
      peakDayKwh += kwh
    } else {
      let isOffpeak: boolean

      if (isEnerocoopSpecialOffer) {
        isOffpeak = getEnerocoopOffpeakHours(offer.name, hour, itemIsWeekend, itemIsWinter)
      } else {
        isOffpeak = isOffpeakHourInConfig(hour, context.offpeakConfigAt(item.dateOnly))
      }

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
  return { hcWinterKwh, hpWinterKwh, hcSummerKwh, hpSummerKwh, peakDayKwh, winterCost, summerCost, peakDayCost, energyCost }
}
