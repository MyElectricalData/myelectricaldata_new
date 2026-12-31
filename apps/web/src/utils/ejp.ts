/**
 * Option EJP d'EDF (issue #299), même règle que les exports (services/exporters/ejp_rule.py) : la table
 * apps/api/tests/fixtures/ejp_rule.json est relue par un test de chaque côté.
 *
 * Un jour EJP est en pointe de 7 h à 1 h le lendemain ; tout le reste est en heures normales, sans heures creuses. Il
 * n'y a de jour EJP que du 1er novembre au 31 mars. Un jour d'hiver absent du calendrier est inconnu : il est exclu
 * et signalé, jamais supposé normal ni réparti sur les heures creuses du compteur.
 */
import { CUSTOM_PROVIDER_ID } from '@/api/energy'
import { hasPeriods, seasonOf, type OffpeakOffer, type OffpeakRange } from './offpeakHours'

/** Jours connus du calendrier (YYYY-MM-DD) : vrai pour un jour EJP */
export type EjpCalendar = ReadonlyMap<string, boolean>

export interface EjpDay {
  date: string
  is_peak: boolean
  updated_at?: string | null
}

/** Heures de pointe, pour les libellés */
export const EJP_PEAK_HOURS = '7h à 1h le lendemain'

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
