/**
 * Option EJP d'EDF (issue #299), même règle que les exports (services/exporters/ejp_rule.py) : la table
 * apps/api/tests/fixtures/ejp_rule.json est relue par un test de chaque côté.
 *
 * Un jour EJP est en pointe de 7 h à 1 h le lendemain ; tout le reste est en heures normales, sans heures creuses. Il
 * n'y a de jour EJP que du 1er novembre au 31 mars. Un jour d'hiver absent du calendrier est inconnu : il est exclu
 * et signalé, jamais supposé normal ni réparti sur les heures creuses du compteur.
 */
import { CUSTOM_PROVIDER_ID } from '@/api/energy'
import type { ConsumptionPoint } from './simulatorReadings'
import { hasPeriods, offpeakFraction, seasonOf, type OffpeakOffer, type OffpeakRange } from './offpeakHours'

/** Jours connus du calendrier (YYYY-MM-DD) : vrai pour un jour EJP */
export type EjpCalendar = ReadonlyMap<string, boolean>

export interface EjpDay {
  date: string
  is_peak: boolean
  updated_at?: string | null
}

/** Heures de pointe, pour les libellés */
export const EJP_PEAK_HOURS = '7h à 1h le lendemain'

/** « 1 jour EJP », « 22 jours EJP » */
export const ejpDaysLabel = (count: number) => `${count} ${count > 1 ? 'jours' : 'jour'} EJP`

const isEjp = (option?: string | null) => (option ?? '').trim().toUpperCase() === 'EJP'

/**
 * PDL en EJP : l'offre choisie l'emporte sur l'option du compteur, sauf une offre à prix unique du catalogue, qui
 * garde la répartition du compteur (même règle que tariff.effective_option dans les exports).
 */
export function isEjpTariff(option?: string | null, offer?: (OffpeakOffer & { provider_id?: string | null }) | null): boolean {
  if (offer && (hasPeriods(offer) || offer.provider_id === CUSTOM_PROVIDER_ID)) return isEjp(offer.offer_type)
  return isEjp(option)
}

/** Veille d'un jour YYYY-MM-DD, sans passer par le fuseau du navigateur */
const previousDay = (day: string): string => {
  const [year, month, date] = day.split('-').map(Number)
  return new Date(Date.UTC(year, month - 1, date - 1)).toISOString().slice(0, 10)
}

const isPeak = (day: string, calendar: EjpCalendar): boolean | undefined =>
  seasonOf(day) === 'summer' ? false : calendar.get(day)

/**
 * Plages en heures normales d'un jour civil de Paris ; null si ce jour, ou sa veille (dont la pointe finit à 1 h),
 * est inconnu. Ne pas remplacer null par les plages du compteur : l'EJP n'a pas d'heures creuses.
 */
export function ejpOffpeakRanges(day: string, calendar: EjpCalendar): OffpeakRange[] | null {
  const key = day.slice(0, 10)
  const today = isPeak(key, calendar)
  const eve = isPeak(previousDay(key), calendar)
  if (today === undefined || eve === undefined) return null
  return [{ startHour: eve ? 1 : 0, startMin: 0, endHour: today ? 7 : 24, endMin: 0 }]
}

/** Calendrier jour -> jour EJP ou non ; une ligne illisible est ignorée (le jour reste inconnu) */
export function buildEjpCalendar(days: ReadonlyArray<EjpDay> | null | undefined): Map<string, boolean> {
  return new Map((days ?? []).filter(day => day?.date && typeof day.is_peak === 'boolean').map(day => [day.date, day.is_peak]))
}

/** Jours exclus d'une période faute de calendrier : nombre, premier et dernier (YYYY-MM-DD) */
export interface EjpUnknownDays {
  count: number
  firstDay: string
  lastDay: string
}

/** Résumé des jours inconnus, undefined s'il n'y en a pas */
export function summarizeEjpUnknownDays(days: Iterable<string>): EjpUnknownDays | undefined {
  const sorted = Array.from(new Set(days)).sort()
  return sorted.length > 0 ? { count: sorted.length, firstDay: sorted[0], lastDay: sorted[sorted.length - 1] } : undefined
}

/**
 * Export JSON d'un PDL ou d'une offre en EJP : ses valeurs hcKwh, hpCost... sont des heures normales et de pointe, pas
 * des heures creuses et pleines. Renomme ces clés à tous les niveaux (normalKwh, peakCost...).
 */
export function toEjpExport(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(toEjpExport)
  if (value === null || typeof value !== 'object' || value instanceof Date) return value
  return Object.fromEntries(Object.entries(value).map(([key, item]) => [
    key.replace(/^hc(?=[A-Z])/, 'normal').replace(/^hp(?=[A-Z])/, 'peak'), toEjpExport(item),
  ]))
}

/** Jours inconnus de plusieurs périodes affichées ensemble (elles ne se recoupent pas) */
export function mergeEjpUnknownDays(periods: ReadonlyArray<EjpUnknownDays | undefined>): EjpUnknownDays | undefined {
  const known = periods.filter((days): days is EjpUnknownDays => days !== undefined)
  const bounds = summarizeEjpUnknownDays(known.flatMap(days => [days.firstDay, days.lastDay]))
  return bounds && { ...bounds, count: known.reduce((sum, days) => sum + days.count, 0) }
}

/** Consommation en EJP (kWh) d'une période, et jours exclus faute de calendrier */
export interface EjpSplit {
  normalKwh: number
  peakKwh: number
  /** Jours EJP de la période */
  peakDays: number
  unknownDays?: EjpUnknownDays
}

/** Répartit les relevés du simulateur (Wh) au prorata des minutes ; un jour inconnu n'est compté nulle part */
export function splitEjpConsumption(
  points: Iterable<Pick<ConsumptionPoint, 'dateOnly' | 'hour' | 'minute' | 'durationMinutes' | 'value'>>,
  calendar: EjpCalendar,
): EjpSplit {
  let normalKwh = 0
  let peakKwh = 0
  const rangesByDay = new Map<string, OffpeakRange[] | null>()
  for (const { dateOnly, hour, minute, durationMinutes, value } of points) {
    let ranges = rangesByDay.get(dateOnly)
    if (ranges === undefined) {
      ranges = ejpOffpeakRanges(dateOnly, calendar)
      rangesByDay.set(dateOnly, ranges)
    }
    if (ranges === null) continue
    const kwh = value / 1000
    const normal = kwh * offpeakFraction(hour, minute, durationMinutes, ranges)
    normalKwh += normal
    peakKwh += kwh - normal
  }
  const days = Array.from(rangesByDay.keys())
  return {
    normalKwh,
    peakKwh,
    peakDays: days.filter(day => isPeak(day, calendar)).length,
    unknownDays: summarizeEjpUnknownDays(days.filter(day => rangesByDay.get(day) === null)),
  }
}
