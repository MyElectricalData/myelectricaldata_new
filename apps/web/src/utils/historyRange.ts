/**
 * Profondeur d'historique demandée au backend (MED-64).
 *
 * Enedis ne sert que 3 ans de journalier et 2 ans de courbe de charge : c'est la fenêtre demandée par
 * défaut. En mode client, la base locale peut remonter bien plus loin (import de l'historique V1) :
 * on part alors de la donnée locale la plus ancienne, lue dans le statut de synchro du PDL.
 */

/** Clés `<data_type>_<granularité>` des statuts de synchro du client (GET /sync/status/{pdl}) */
export type SyncTypeKey =
  | 'consumption_daily'
  | 'consumption_detailed'
  | 'production_daily'
  | 'production_detailed'
  | 'max_power_daily'

/** Statut de synchro d'un PDL, réduit à ce qui borne l'historique */
export interface LocalSyncStatus {
  sync_types?: Record<string, { oldest_data_date?: string | null } | undefined>
}

const ISO_DATE = /^\d{4}-\d{2}-\d{2}$/
const DAY_MS = 24 * 60 * 60 * 1000

/**
 * Début de la plage à demander : la donnée locale la plus ancienne si elle précède la fenêtre Enedis,
 * sinon la fenêtre elle-même (ses trous restent à combler par la passerelle).
 */
export function historyStartDate(windowStart: string, oldestLocal?: string | null): string {
  if (!oldestLocal || !ISO_DATE.test(oldestLocal)) return windowStart
  return oldestLocal < windowStart ? oldestLocal : windowStart
}

/** Donnée locale la plus ancienne d'un type, ou null (type jamais synchronisé, statut indisponible) */
export function oldestLocalDate(status: LocalSyncStatus | null | undefined, key: SyncTypeKey): string | null {
  return status?.sync_types?.[key]?.oldest_data_date ?? null
}

/** Profondeur lisible d'une plage YYYY-MM-DD : « 3 ans », « 1 an », « 8 mois » */
export function formatHistoryDepth(start: string, end: string): string {
  const days = (Date.parse(end) - Date.parse(start)) / DAY_MS
  if (days >= 350) {
    const years = Math.round(days / 365.25)
    return years === 1 ? '1 an' : `${years} ans`
  }
  return `${Math.max(1, Math.round(days / 30.44))} mois`
}

const isoDay = (date: Date) => date.toISOString().slice(0, 10)

/** Preset de la période d'analyse (miroir de DatePreset du store, sans en importer le state) */
export type AnalysisPreset = 'rolling' | 'calendar' | 'tempo' | 'custom'

/** Une période d'analyse et la même plage un an avant (comparaison N-1). Bornes à minuit UTC, fins INCLUSES. */
export interface AnalysisPeriodBlock {
  label: string
  start: Date
  end: Date
  previousStart: Date
  previousEnd: Date
}

const utcDay = (year: number, month0: number, day: number) => new Date(Date.UTC(year, month0, day))
const daysInUtcMonth = (year: number, month0: number) => new Date(Date.UTC(year, month0 + 1, 0)).getUTCDate()
const addUtcDays = (date: Date, days: number) => new Date(date.getTime() + days * DAY_MS)

/** Même jour `years` ans plus tard (ou plus tôt), ramené au dernier jour du mois (29/02 → 28/02) */
function shiftUtcYears(date: Date, years: number): Date {
  const year = date.getUTCFullYear() + years
  const month0 = date.getUTCMonth()
  return utcDay(year, month0, Math.min(date.getUTCDate(), daysInUtcMonth(year, month0)))
}

/** Jour/mois de début des périodes selon le preset ; null = année glissante */
function presetReference(
  preset: AnalysisPreset,
  customDate?: { day: number; month: number },
): { day: number; month: number } | null {
  switch (preset) {
    case 'calendar':
      return { day: 1, month: 1 }
    case 'tempo':
      return { day: 1, month: 9 }
    case 'custom': {
      if (!customDate) return null
      // Jour ramené sur un jour valide chaque année (31/09 → 30/09, 29/02 → 28/02), comme le store
      const maxDay = new Date(Date.UTC(2001, customDate.month, 0)).getUTCDate()
      return { day: Math.min(Math.max(customDate.day, 1), maxDay), month: customDate.month }
    }
    default:
      return null
  }
}

/**
 * Périodes d'analyse (MED-38), helper unique de Consommation, HC/HP, Production, Consommation en euros et Bilan.
 *
 * - `mostRecent` : dernière date disponible (fin du bloc courant), `oldest` : donnée la plus ancienne.
 * - Blocs du plus récent au plus ancien, autant que l'historique en contient (un bloc est gardé tant que sa fin
 *   atteint `oldest`, MED-64), disjoints et contigus. Le bloc courant s'arrête à `mostRecent`.
 * - `rolling` (et `custom` sans date) : tranches d'un an en arrière de `mostRecent`, libellées par leur année de fin.
 *   `calendar` : du 1er janvier, libellé « 2026 ». `tempo` et `custom` : du jour de référence, libellé « 2025-2026 ».
 * - Bornes à minuit UTC (les relevés journaliers sont à minuit UTC) : comparer les relevés par JOUR (`isoDay`).
 */
export function analysisPeriodBlocks(
  preset: AnalysisPreset,
  customDate: { day: number; month: number } | undefined,
  mostRecent: Date,
  oldest: Date,
): AnalysisPeriodBlock[] {
  const last = utcDay(mostRecent.getUTCFullYear(), mostRecent.getUTCMonth(), mostRecent.getUTCDate())
  const ref = presetReference(preset, customDate)
  const withPrevious = (label: string, start: Date, end: Date): AnalysisPeriodBlock => ({
    label,
    start,
    end,
    previousStart: shiftUtcYears(start, -1),
    previousEnd: shiftUtcYears(end, -1),
  })

  const blocks: AnalysisPeriodBlock[] = []
  if (!ref) {
    for (let i = 0; i === 0 || shiftUtcYears(last, -i) >= oldest; i++) {
      const end = shiftUtcYears(last, -i)
      const start = addUtcDays(shiftUtcYears(last, -(i + 1)), 1)
      blocks.push(withPrevious(String(end.getUTCFullYear()), start, end))
    }
    return blocks
  }

  const refIn = (year: number) => utcDay(year, ref.month - 1, ref.day)
  const currentStartYear = refIn(last.getUTCFullYear()) <= last ? last.getUTCFullYear() : last.getUTCFullYear() - 1
  for (let i = 0; ; i++) {
    const startYear = currentStartYear - i
    const fullEnd = addUtcDays(refIn(startYear + 1), -1)
    const end = fullEnd > last ? last : fullEnd
    if (i > 0 && end < oldest) break
    const label = preset === 'calendar' ? String(startYear) : `${startYear}-${startYear + 1}`
    blocks.push(withPrevious(label, refIn(startYear), end))
  }
  return blocks
}

/** Le jour (YYYY-MM-DD) d'un relevé appartient-il à [start, end] (fins incluses) ? */
export function isDayInRange(day: string, start: Date, end: Date): boolean {
  return day >= isoDay(start) && day <= isoDay(end)
}

/** Borne d'une période en JJ/MM/AAAA : à minuit UTC, le fuseau du navigateur la ferait changer de jour (MED-319) */
export function formatPeriodDay(date: Date): string {
  return date.toLocaleDateString('fr-FR', { day: '2-digit', month: '2-digit', year: 'numeric', timeZone: 'UTC' })
}

/** Libellé d'un mois YYYY-MM, sans passer par le fuseau du navigateur (à l'ouest de Greenwich : le mois d'avant) */
export const monthLabelOf = (month: string, options: Intl.DateTimeFormatOptions) =>
  new Date(`${month}-01`).toLocaleDateString('fr-FR', { ...options, timeZone: 'UTC' })

/** Jours comparés au jour affiché d'une courbe : 7 jours avant, et la même date un an avant */
export interface ComparedDays {
  week: string
  year: string
  /** Un 29 février n'a pas de même date un an avant : on le dit, sans se rabattre sur un jour voisin */
  yearExists: boolean
}

/** Jours comparés (YYYY-MM-DD) à partir du jour AFFICHÉ, jamais du rang de l'onglet : un jour peut manquer (MED-319) */
export function comparedDays(day: string): ComparedDays {
  const [year, month, dayOfMonth] = day.split('-')
  return {
    week: isoDay(addUtcDays(utcDay(Number(year), Number(month) - 1, Number(dayOfMonth)), -7)),
    year: `${Number(year) - 1}-${month}-${dayOfMonth}`,
    yearExists: !day.endsWith('-02-29'),
  }
}

/**
 * Fin de la période d'analyse : la dernière date disponible (comme la page Consommation), sinon hier
 * (calendrier local). Une date illisible ou à venir retombe sur hier. Minuit UTC.
 */
export function analysisReferenceDate(lastAvailable: string | null | undefined, now: Date = new Date()): Date {
  const yesterday = utcDay(now.getFullYear(), now.getMonth(), now.getDate() - 1)
  const day = lastAvailable?.slice(0, 10) ?? ''
  if (!ISO_DATE.test(day)) return yesterday
  const date = new Date(`${day}T00:00:00.000Z`)
  if (isNaN(date.getTime()) || date > yesterday) return yesterday
  return date
}

/**
 * Morceaux de 365 jours au plus d'une plage [start, end] à fin INCLUSE (YYYY-MM-DD), pour les appels
 * journaliers : le client API ajoute un jour à la fin avant l'appel (`toExclusiveEnd`, l'API excluant la
 * sienne), donc chaque morceau reprend au lendemain de la fin du précédent. Reprendre à la fin du précédent
 * lirait deux fois le jour de frontière.
 */
export function splitYearlyChunks(start: string, end: string): Array<{ start: string; end: string }> {
  const endMs = Date.parse(end)
  if (!(Date.parse(start) <= endMs)) return [{ start, end }]
  const chunks: Array<{ start: string; end: string }> = []
  let current = Date.parse(start)
  while (current <= endMs) {
    const chunkEnd = Math.min(current + 364 * DAY_MS, endMs)
    chunks.push({ start: isoDay(new Date(current)), end: isoDay(new Date(chunkEnd)) })
    current = chunkEnd + DAY_MS
  }
  return chunks
}

/**
 * Premier jour sélectionnable dans le calendrier de la courbe de charge : la fenêtre Enedis (2 ans), ou la
 * donnée locale la plus ancienne quand la courbe en cache remonte plus loin (import V1, mode client).
 */
export function detailCalendarStart(windowStart: Date, availableDates: Iterable<string>): Date {
  let oldest: string | null = null
  for (const day of availableDates) {
    if (ISO_DATE.test(day) && (oldest === null || day < oldest)) oldest = day
  }
  if (oldest === null) return windowStart
  const oldestDate = new Date(oldest)
  return oldestDate < windowStart ? oldestDate : windowStart
}

/**
 * Superpose des périodes d'analyse par numéro de mois, pour les courbes annuelles (une colonne `<prefix>_<label>`
 * par période). Une période qui commence en cours de mois (13/10) touche deux fois le même mois civil (octobre de
 * l'année de début, puis celui de l'année de fin) : les deux moitiés s'additionnent, sinon la seconde écrase la
 * première et la courbe ne recolle plus avec les cartes (MED-38). Lignes triées par numéro de mois.
 */
export function overlayMonthsByNumber<M extends { month: string }>(
  periods: ReadonlyArray<{ label: string; byMonth: ReadonlyArray<M> }>,
  field: keyof M & string,
  prefix: string,
): Array<Record<string, string | number>> {
  const rows = new Map<string, Record<string, string | number>>()
  for (const period of periods) {
    for (const monthData of period.byMonth) {
      const monthNum = monthData.month.substring(5, 7)
      let row = rows.get(monthNum)
      if (!row) {
        row = {
          monthLabel: monthLabelOf(monthData.month, { month: 'short' }),
          monthNum,
        }
        rows.set(monthNum, row)
      }
      const key = `${prefix}_${period.label}`
      row[key] = (Number(row[key]) || 0) + Number(monthData[field])
    }
  }
  return Array.from(rows.values()).sort((a, b) => String(a.monthNum).localeCompare(String(b.monthNum)))
}
