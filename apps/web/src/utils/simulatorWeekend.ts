/**
 * Règle des offres à tarif de week-end (jours entiers au prix réduit, heures creuses de semaine), partagée par
 * le simulateur (computeWeekendCost) et la page Euro (useConsumptionEuroCalcs), MED-306.
 */
import type { ConsumptionPoint } from './simulatorReadings'
import { isOffpeakHourInConfig, isOffpeakTime, type OffpeakConfig, type OffpeakRange } from './offpeakHours'

/** Prix en nombre ou en chaîne : l'API rend des chaînes. */
type Price = number | string | null | undefined

export interface WeekendOffer {
  offer_type?: string | null
  base_price?: Price
  base_price_weekend?: Price
  hc_price?: Price
  hp_price?: Price
  hc_price_weekend?: Price
  /** Jamais lu : le jour réduit est entièrement en heures creuses */
  hp_price_weekend?: Price
}

export interface WeekendRule {
  /** Un seul prix par jour (base), ou heures creuses et pleines en semaine (hc) */
  kind: 'base' | 'hc'
  /** Heures creuses de semaine : celles du compteur, ou 23h-6h fixées par le fournisseur */
  weekday: 'meter' | 'night'
}

export interface WeekendContext {
  /** Nom du fournisseur de l'offre, undefined si inconnu */
  providerName: string | null | undefined
  /** Heures creuses du compteur au jour du relevé (offpeakConfigResolver) */
  offpeakConfigAt: (day: string) => OffpeakConfig | undefined
}

export interface WeekendCost {
  baseWeekdayKwh: number
  baseWeekendKwh: number
  hcKwh: number
  hpKwh: number
  /** Énergie des jours entiers au prix réduit d'une offre à heures creuses */
  hcWeekendKwh: number
  energyCost: number
}

/** WEEKEND : ancien type, sans offre au catalogue, traité comme HC_NUIT_WEEKEND. */
const RULES = new Map<string, WeekendRule>([
  ['BASE_WEEKEND', { kind: 'base', weekday: 'meter' }],
  ['HC_WEEKEND', { kind: 'hc', weekday: 'meter' }],
  ['HC_NUIT_WEEKEND', { kind: 'hc', weekday: 'night' }],
  ['WEEKEND', { kind: 'hc', weekday: 'night' }],
])

/** Règle d'une offre à tarif de week-end, null pour les autres types d'offre. */
export function weekendRuleOf(offer: Pick<WeekendOffer, 'offer_type'>): WeekendRule | null {
  return RULES.get(offer.offer_type ?? '') ?? null
}

/** Jour (YYYY-MM-DD, jour de Paris) entièrement au prix réduit : samedi et dimanche. */
export function isReducedDay(day: string): boolean {
  const weekday = new Date(`${day}T00:00:00Z`).getUTCDay()
  return weekday === 0 || weekday === 6
}

const FULL_DAY: OffpeakRange[] = [{ startHour: 0, startMin: 0, endHour: 24, endMin: 0 }]
const NIGHT: OffpeakRange[] = [{ startHour: 23, startMin: 0, endHour: 6, endMin: 0 }]

/** Heures creuses imposées par l'offre un jour donné, null quand ce sont celles du compteur. */
export function weekendOffpeakRanges(rule: WeekendRule, day: string): OffpeakRange[] | null {
  if (rule.kind === 'hc' && isReducedDay(day)) return FULL_DAY
  return rule.weekday === 'night' ? NIGHT : null
}

const toNumber = (price: Price): number => Number(price) || 0

/** Prix HC et HP (€/kWh) un jour donné. Sans prix de week-end : prix de base, ou prix des heures creuses. */
export function weekendDayPrices(offer: WeekendOffer, rule: WeekendRule, day: string): { hcPrice: number; hpPrice: number } {
  const isReduced = isReducedDay(day)
  if (rule.kind === 'base') {
    const price = (isReduced && toNumber(offer.base_price_weekend)) || toNumber(offer.base_price)
    return { hcPrice: price, hpPrice: price }
  }
  if (!isReduced) return { hcPrice: toNumber(offer.hc_price), hpPrice: toNumber(offer.hp_price) }
  const price = toNumber(offer.hc_price_weekend) || toNumber(offer.hc_price)
  return { hcPrice: price, hpPrice: price }
}

/** Coût de l'énergie d'une offre à tarif de week-end ; zéro partout pour un autre type d'offre. */
export function computeWeekendCost(
  points: readonly ConsumptionPoint[],
  offer: WeekendOffer,
  context: WeekendContext,
): WeekendCost {
  const cost: WeekendCost = { baseWeekdayKwh: 0, baseWeekendKwh: 0, hcKwh: 0, hpKwh: 0, hcWeekendKwh: 0, energyCost: 0 }
  const rule = weekendRuleOf(offer)
  if (!rule) return cost

  // Une fois par jour : le simulateur chiffre chaque offre sur toute la courbe
  const days = new Map<string, { isReduced: boolean; ranges: OffpeakRange[] | null }>()
  const hasBaseWeekendPrice = toNumber(offer.base_price_weekend) > 0

  for (const { dateOnly, hour, value } of points) {
    const kwh = value / 1000
    let day = days.get(dateOnly)
    if (!day) {
      day = { isReduced: isReducedDay(dateOnly), ranges: weekendOffpeakRanges(rule, dateOnly) }
      days.set(dateOnly, day)
    }
    if (rule.kind === 'base') {
      if (day.isReduced && hasBaseWeekendPrice) cost.baseWeekendKwh += kwh
      else cost.baseWeekdayKwh += kwh
    } else if (day.isReduced) {
      cost.hcWeekendKwh += kwh
    } else if (day.ranges ? isOffpeakTime(hour || 0, 0, day.ranges) : isOffpeakHourInConfig(hour || 0, context.offpeakConfigAt(dateOnly))) {
      cost.hcKwh += kwh
    } else {
      cost.hpKwh += kwh
    }
  }

  cost.energyCost = rule.kind === 'base'
    ? cost.baseWeekdayKwh * toNumber(offer.base_price) + cost.baseWeekendKwh * toNumber(offer.base_price_weekend)
    : cost.hcKwh * toNumber(offer.hc_price) + cost.hpKwh * toNumber(offer.hp_price)
      + cost.hcWeekendKwh * (toNumber(offer.hc_price_weekend) || toNumber(offer.hc_price))
  return cost
}
