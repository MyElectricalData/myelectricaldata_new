/**
 * Heures creuses du compteur au simulateur, et coût des offres heures pleines / heures creuses (MED-310).
 */
import type { ConsumptionPoint } from './simulatorReadings'
import {
  isFullOffpeakDay, isOffpeakHourInConfig, offpeakConfigResolver, offpeakRangesResolver, parseFullOffpeakDays, type OffpeakConfig,
} from './offpeakHours'
import { isWeekend } from './simulatorSeasonal'

/** Part d'un relevé en heures creuses du compteur, entre 0 et 1. */
export type OffpeakShareOf = (point: ConsumptionPoint) => number

/**
 * Part creuse des relevés d'après les heures creuses du compteur. Calculée une seule fois par relevé : le
 * simulateur chiffre des centaines d'offres sur la même courbe.
 */
export function meterOffpeakShare(offpeakConfig?: OffpeakConfig): OffpeakShareOf {
  const configAt = offpeakConfigResolver(offpeakConfig)
  // Jours cochés entièrement creux : même règle que la page Euro, heures pleines le reste du temps sans plage
  const hasFullDays = parseFullOffpeakDays(offpeakConfig).length > 0
  const rangesAt = offpeakRangesResolver(offpeakConfig)
  const isOffpeak = ({ dateOnly, hour }: ConsumptionPoint) => {
    if (hasFullDays && isFullOffpeakDay(dateOnly, offpeakConfig)) return true
    if (hasFullDays && !rangesAt(dateOnly).some(r => r.startHour !== r.endHour || r.startMin !== r.endMin)) return false
    return isOffpeakHourInConfig(hour || 0, configAt(dateOnly))
  }
  const shares = new WeakMap<ConsumptionPoint, number>()
  return (point) => {
    let share = shares.get(point)
    if (share === undefined) {
      share = isOffpeak(point) ? 1 : 0
      shares.set(point, share)
    }
    return share
  }
}

export interface HcHpOffer {
  hc_price: number
  hp_price: number
  hc_price_weekend?: number | null
  hp_price_weekend?: number | null
}

export interface HcHpCost {
  hcKwh: number
  hpKwh: number
  hcWeekendKwh: number
  hpWeekendKwh: number
  energyCost: number
}

/** Coût de l'énergie d'une offre heures pleines / heures creuses, avec ses prix de week-end éventuels. */
export function computeHcHpCost(
  points: readonly ConsumptionPoint[],
  offer: HcHpOffer,
  offpeakShareOf: OffpeakShareOf,
): HcHpCost {
  let hcKwh = 0
  let hpKwh = 0
  let hcWeekendKwh = 0
  let hpWeekendKwh = 0
  const hasWeekendPricing = !!(offer.hc_price_weekend || offer.hp_price_weekend)

  for (const point of points) {
    const kwh = point.value / 1000
    const hc = kwh * offpeakShareOf(point)
    if (hasWeekendPricing && isWeekend(point.date)) {
      hcWeekendKwh += hc
      hpWeekendKwh += kwh - hc
    } else {
      hcKwh += hc
      hpKwh += kwh - hc
    }
  }

  const energyCost = hcKwh * offer.hc_price + hpKwh * offer.hp_price
    + (hcWeekendKwh * (offer.hc_price_weekend || offer.hc_price) + hpWeekendKwh * (offer.hp_price_weekend || offer.hp_price))
  return { hcKwh, hpKwh, hcWeekendKwh, hpWeekendKwh, energyCost }
}
