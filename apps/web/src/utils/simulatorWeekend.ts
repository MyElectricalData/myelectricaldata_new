/**
 * Règle des offres à tarif de week-end (jours entiers au prix réduit, heures creuses de semaine), partagée par
 * le simulateur (computeWeekendCost) et la page Euro (useConsumptionEuroCalcs), MED-306.
 */
import type { ConsumptionPoint } from './simulatorReadings'
import { isFrenchHoliday } from './frenchHolidays'
import { isOffpeakTime, type OffpeakRange } from './offpeakHours'
import type { OffpeakShareOf } from './simulatorOffpeak'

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
  /** Jours fériés nationaux au prix réduit, comme le week-end */
  holidays: boolean
  /** Heures creuses du compteur prises par défaut : le fournisseur peut en fixer d'autres */
  meterIsDefault?: boolean
}

export interface WeekendContext {
  /** Nom du fournisseur de l'offre, undefined si inconnu */
  providerName: string | null | undefined
  /** Part de chaque relevé en heures creuses du compteur (meterOffpeakShare) */
  offpeakShareOf: OffpeakShareOf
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

/**
 * Règle d'un fournisseur inconnu : week-end seul au prix réduit.
 * WEEKEND : ancien type, sans offre au catalogue, traité comme HC_NUIT_WEEKEND.
 */
const DEFAULT_RULES = new Map<string, WeekendRule>([
  ['BASE_WEEKEND', { kind: 'base', weekday: 'meter', holidays: false }],
  ['HC_WEEKEND', { kind: 'hc', weekday: 'meter', holidays: false }],
  ['HC_NUIT_WEEKEND', { kind: 'hc', weekday: 'night', holidays: false }],
  ['WEEKEND', { kind: 'hc', weekday: 'night', holidays: false }],
])

/** Règles vérifiées dans les textes des fournisseurs, par « fournisseur|type » : un même type en couvre plusieurs. */
const PROVIDER_RULES = new Map<string, WeekendRule>([
  // Zen Week-End et Zen Week-End Plus : CGV d'EDF en ligne le 30/12/2026 (jours fériés nationaux)
  ['edf|BASE_WEEKEND', { kind: 'base', weekday: 'meter', holidays: true }],
  ['edf|HC_WEEKEND', { kind: 'hc', weekday: 'meter', holidays: true }],
  // Happy Week-end : page commerciale d'Engie d'octobre 2026, conditions générales non lues
  ['engie|BASE_WEEKEND', { kind: 'base', weekday: 'meter', holidays: true }],
  // FlexiWatt Nuit & Week-end : annexe tarifaire d'Enercoop d'août 2026, note 3 (23h-6h, week-ends, jours fériés)
  ['enercoop|HC_NUIT_WEEKEND', { kind: 'hc', weekday: 'night', holidays: true }],
  // Week-end : grille d'OHM du 04/09/2026, notes 2 et 3. Heures creuses du compteur par défaut (OHM peut en fixer
  // d'autres), week-end du samedi 0h au dimanche 23h59, jours fériés non cités
  ['ohm|HC_NUIT_WEEKEND', { kind: 'hc', weekday: 'meter', holidays: false, meterIsDefault: true }],
])

/** Clé d'un fournisseur : « OHM », « Ohm Énergie » et « OHM Energie » (import, contributions) donnent « ohm ». */
function providerKey(name: string | null | undefined): string {
  return (name ?? '').normalize('NFD').toLowerCase().replace(/[^a-z0-9]/g, '').replace(/energie$/, '')
}

/** Règle d'une offre à tarif de week-end, null pour les autres types d'offre. */
export function weekendRuleOf(
  offer: Pick<WeekendOffer, 'offer_type'>,
  providerName: string | null | undefined,
): WeekendRule | null {
  const type = offer.offer_type ?? ''
  return PROVIDER_RULES.get(`${providerKey(providerName)}|${type}`) ?? DEFAULT_RULES.get(type) ?? null
}

/** Jour (YYYY-MM-DD, jour de Paris) entièrement au prix réduit : samedi, dimanche et, selon l'offre, férié national. */
export function isReducedDay(rule: WeekendRule, day: string): boolean {
  const weekday = new Date(`${day}T00:00:00Z`).getUTCDay()
  return weekday === 0 || weekday === 6 || (rule.holidays && isFrenchHoliday(day))
}

const FULL_DAY: OffpeakRange[] = [{ startHour: 0, startMin: 0, endHour: 24, endMin: 0 }]
const NIGHT: OffpeakRange[] = [{ startHour: 23, startMin: 0, endHour: 6, endMin: 0 }]

/** Heures creuses imposées par l'offre un jour donné, null quand ce sont celles du compteur. */
export function weekendOffpeakRanges(rule: WeekendRule, day: string): OffpeakRange[] | null {
  if (rule.kind === 'hc' && isReducedDay(rule, day)) return FULL_DAY
  return rule.weekday === 'night' ? NIGHT : null
}

const toNumber = (price: Price): number => Number(price) || 0

/** Prix HC et HP (€/kWh) un jour donné. Sans prix de week-end : prix de base, ou prix des heures creuses. */
export function weekendDayPrices(offer: WeekendOffer, rule: WeekendRule, day: string): { hcPrice: number; hpPrice: number } {
  const isReduced = isReducedDay(rule, day)
  if (rule.kind === 'base') {
    const price = (isReduced && toNumber(offer.base_price_weekend)) || toNumber(offer.base_price)
    return { hcPrice: price, hpPrice: price }
  }
  if (!isReduced) return { hcPrice: toNumber(offer.hc_price), hpPrice: toNumber(offer.hp_price) }
  const price = toNumber(offer.hc_price_weekend) || toNumber(offer.hc_price)
  return { hcPrice: price, hpPrice: price }
}

/** « Week-end », ou « Week-end et jours fériés » quand ils comptent pour cette offre. */
export function weekendLabel(offer: Pick<WeekendOffer, 'offer_type'>, providerName: string | null | undefined): string {
  return weekendRuleOf(offer, providerName)?.holidays ? 'Week-end et jours fériés' : 'Week-end'
}

/** Coût de l'énergie d'une offre à tarif de week-end ; zéro partout pour un autre type d'offre. */
export function computeWeekendCost(
  points: readonly ConsumptionPoint[],
  offer: WeekendOffer,
  context: WeekendContext,
): WeekendCost {
  const cost: WeekendCost = { baseWeekdayKwh: 0, baseWeekendKwh: 0, hcKwh: 0, hpKwh: 0, hcWeekendKwh: 0, energyCost: 0 }
  const rule = weekendRuleOf(offer, context.providerName)
  if (!rule) return cost

  // Une fois par jour : le simulateur chiffre chaque offre sur toute la courbe
  const days = new Map<string, { isReduced: boolean; ranges: OffpeakRange[] | null }>()
  const hasBaseWeekendPrice = toNumber(offer.base_price_weekend) > 0

  for (const point of points) {
    const { dateOnly, hour } = point
    const kwh = point.value / 1000
    let day = days.get(dateOnly)
    if (!day) {
      day = { isReduced: isReducedDay(rule, dateOnly), ranges: weekendOffpeakRanges(rule, dateOnly) }
      days.set(dateOnly, day)
    }
    if (rule.kind === 'base') {
      if (day.isReduced && hasBaseWeekendPrice) cost.baseWeekendKwh += kwh
      else cost.baseWeekdayKwh += kwh
    } else if (day.isReduced) {
      cost.hcWeekendKwh += kwh
    } else {
      const hcKwh = kwh * (day.ranges ? Number(isOffpeakTime(hour || 0, 0, day.ranges)) : context.offpeakShareOf(point))
      cost.hcKwh += hcKwh
      cost.hpKwh += kwh - hcKwh
    }
  }

  cost.energyCost = rule.kind === 'base'
    ? cost.baseWeekdayKwh * toNumber(offer.base_price) + cost.baseWeekendKwh * toNumber(offer.base_price_weekend)
    : cost.hcKwh * toNumber(offer.hc_price) + cost.hpKwh * toNumber(offer.hp_price)
      + cost.hcWeekendKwh * (toNumber(offer.hc_price_weekend) || toNumber(offer.hc_price))
  return cost
}
