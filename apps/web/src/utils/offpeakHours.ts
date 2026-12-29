// Utility functions for off-peak hours calculations
import { isZenFlexOffer } from './zenFlex'

export interface OffpeakRange {
  startHour: number
  startMin: number
  endHour: number
  endMin: number
}

/** Clé des heures creuses saisonnières dans offpeak_hours */
export const SEASONS_KEY = 'seasons'

/** Clé des jours entièrement en heures creuses (0 = lundi … 6 = dimanche), lue par le backend */
export const FULL_OFFPEAK_KEY = 'full_offpeak_weekdays'

/** Jours de semaine entièrement HC, filtrés comme le backend (entiers 0 à 6 uniquement) */
export function parseFullOffpeakDays(offpeakConfig?: unknown): number[] {
  if (!offpeakConfig || typeof offpeakConfig !== 'object' || Array.isArray(offpeakConfig)) return []
  const raw = (offpeakConfig as Record<string, unknown>)[FULL_OFFPEAK_KEY]
  if (!Array.isArray(raw)) return []
  const days = raw.filter((d): d is number => typeof d === 'number' && Number.isInteger(d) && d >= 0 && d <= 6)
  return [...new Set(days)].sort((a, b) => a - b)
}

/**
 * Jour entièrement HC ? Date.getDay() compte dimanche = 0 : on convertit en 0 = lundi, comme le backend.
 * Une chaîne AAAA-MM-JJ est lue à midi pour ne pas changer de jour selon le fuseau.
 */
export function isFullOffpeakDay(day: Date | string, offpeakConfig?: unknown): boolean {
  const days = parseFullOffpeakDays(offpeakConfig)
  if (days.length === 0) return false
  const date = typeof day === 'string' ? new Date(`${day.slice(0, 10)}T12:00:00`) : day
  return days.includes((date.getDay() + 6) % 7)
}

export type OffpeakSeason = 'summer' | 'winter'

/** Plages saisies pour chaque saison (format « HH:MM-HH:MM ») et date de début (AAAA-MM-JJ) */
export interface OffpeakSeasonsConfig {
  since?: string | null
  summer?: string[]
  winter?: string[]
}

/** Plages saisonnières lues : vides pour une saison non saisie */
export interface OffpeakSeasons {
  since: string | null
  summer: OffpeakRange[]
  winter: OffpeakRange[]
}

/** Date locale AAAA-MM-JJ (comparable à la date de début) */
function localDateKey(date: Date): string {
  const pad = (n: number) => n.toString().padStart(2, '0')
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}`
}

/**
 * Jour AAAA-MM-JJ d'un relevé. Une chaîne est le jour donné par l'API (« 2026-04-01 » ou
 * « 2026-04-01T00:00:00 »), soit le jour de Paris d'Enedis, quel que soit le fuseau du navigateur ;
 * une Date est lue dans le calendrier local.
 */
function dayKey(day: Date | string): string {
  return typeof day === 'string' ? day.slice(0, 10) : localDateKey(day)
}

/** Jour de la semaine d'un jour AAAA-MM-JJ, 0 = lundi, 6 = dimanche (indépendant du fuseau) */
function weekdayIndex(key: string): number {
  const [y, m, d] = key.split('-').map(Number)
  const sunday0 = new Date(Date.UTC(y, m - 1, d)).getUTCDay() // 0 = dimanche
  return (sunday0 + 6) % 7
}

/**
 * Saison des heures creuses saisonnalisées (CRE, réforme TURPE 7) :
 * été du 1er avril au 31 octobre, hiver du 1er novembre au 31 mars.
 */
export function seasonOf(day: Date | string): OffpeakSeason {
  const month = Number(dayKey(day).slice(5, 7))
  return month >= 4 && month <= 10 ? 'summer' : 'winter'
}

/**
 * Heures creuses saisonnières de offpeak_hours ({"ranges": [...], "seasons": {...}}),
 * null quand aucune plage saisonnière n'est saisie.
 */
export function parseOffpeakSeasons(offpeakConfig?: unknown): OffpeakSeasons | null {
  if (!offpeakConfig || typeof offpeakConfig !== 'object' || Array.isArray(offpeakConfig)) return null
  const raw = (offpeakConfig as Record<string, unknown>)[SEASONS_KEY]
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return null
  const config = raw as OffpeakSeasonsConfig
  const summer = parseOffpeakHours(Array.isArray(config.summer) ? config.summer : [])
  const winter = parseOffpeakHours(Array.isArray(config.winter) ? config.winter : [])
  if (summer.length === 0 && winter.length === 0) return null
  const since = typeof config.since === 'string' && /^\d{4}-\d{2}-\d{2}/.test(config.since) ? config.since.slice(0, 10) : null
  return { since, summer, winter }
}

/**
 * Au moins une heure creuse lisible : plage habituelle ou saisonnière, ou jour coché entièrement HC
 * (MED-230 : sans plage, le reste du temps est HP, comme dans les exports). Sans rien de cela, les
 * calculs retombent sur le défaut 22h-6h (isOffpeakTime) : `{"ranges": []}` ou une chaîne de contrat
 * illisible (`{"default": "..."}`) sont « renseignés » sans rien dire des heures creuses du PDL.
 */
export function hasOffpeakRanges(offpeakConfig?: unknown): boolean {
  if (!offpeakConfig || typeof offpeakConfig !== 'object') return false
  return parseOffpeakHours(offpeakConfig as Parameters<typeof parseOffpeakHours>[0]).length > 0
    || parseOffpeakSeasons(offpeakConfig) !== null
    || parseFullOffpeakDays(offpeakConfig).length > 0
}

/** Option tarifaire Tempo : heures creuses fixes (22h-6h), hors réforme des heures creuses */
export function isTempoOption(option?: string | null): boolean {
  return (option || '').toUpperCase().includes('TEMPO')
}

/** Heures creuses Tempo fixées au niveau national, quand Enedis ne remonte aucune plage (MED-236, #274) */
export const TEMPO_DEFAULT_OFFPEAK: { ranges: string[] } = Object.freeze({ ranges: Object.freeze(['22:00-06:00']) as string[] })

/**
 * Offre Tempo sans plage HC lisible (ni saisie de l'utilisateur, ni plage Enedis) : les calculs
 * prennent alors 22h-6h. Saisons et jours entiers HC ne comptent pas, Tempo les ignore (ignoreSeasons).
 */
export function isTempoOffpeakFallback(offpeakConfig: unknown, option?: string | null): boolean {
  if (!isTempoOption(option)) return false
  if (!offpeakConfig || typeof offpeakConfig !== 'object') return true
  return parseOffpeakHours(offpeakConfig as Parameters<typeof parseOffpeakHours>[0]).length === 0
}

/**
 * Heures creuses fixées par EDF pour l'Option Flex de Zen Week-End (13h-18h et 20h-8h, tous les jours),
 * mêmes plages que ZEN_FLEX_OFFPEAK_RANGES et que les exports (MED-237).
 */
export const ZEN_FLEX_DEFAULT_OFFPEAK: { ranges: string[] } = Object.freeze({
  ranges: Object.freeze(['13:00-18:00', '20:00-08:00']) as string[],
})

/** Offre choisie pour le PDL, telle que lue dans le catalogue (seuls ces champs servent ici) */
export interface OffpeakOffer {
  offer_type?: string | null
  name?: string | null
  hc_schedules?: unknown
}

/** Types d'offre à heures creuses / pleines, mêmes listes que tariff.py (exports) */
const HC_HP_OFFER_TYPES: ReadonlySet<string> = new Set([
  'HC_HP', 'HC/HP', 'HCHP', 'EJP', 'SEASONAL', 'ZEN_FLEX', 'HC_WEEKEND', 'WEEKEND', 'HC_NUIT_WEEKEND',
])

/** Offre choisie à plusieurs périodes (Tempo, HC/HP, Zen Flex), par opposition à un prix unique */
function hasPeriods(offer?: OffpeakOffer | null): boolean {
  if (!offer) return false
  return isTempoOption(offer.offer_type) || isZenFlexOffer(offer) || HC_HP_OFFER_TYPES.has((offer.offer_type || '').trim().toUpperCase())
}

/**
 * PDL au prix unique : option BASE, sauf offre choisie à plusieurs périodes, qui l'emporte sur l'option
 * comme dans les exports (MED-293, #294).
 */
export function isBasePricing(option?: string | null, offer?: OffpeakOffer | null): boolean {
  return option === 'BASE' && !hasPeriods(offer)
}

/**
 * Heures creuses d'une offre Zen Flex : ses hc_schedules s'ils portent au moins une plage lisible
 * (comme les exports), sinon la grille EDF. Les clés « seasons » et « full_offpeak_weekdays » ne
 * comptent pas : la grille ne change ni avec la saison ni le week-end.
 */
function zenFlexOffpeakHours(offer: OffpeakOffer): unknown {
  const schedules = offer.hc_schedules
  if (schedules && typeof schedules === 'object' && parseOffpeakHours(schedules as Record<string, unknown>).length > 0) {
    return schedules
  }
  return ZEN_FLEX_DEFAULT_OFFPEAK
}

/**
 * Configuration HC à utiliser pour les calculs et l'affichage, par priorité : grille de l'offre Zen Flex
 * choisie (MED-237, quelles que soient l'option et les plages Enedis du PDL), 22h-6h pour une offre Tempo
 * choisie (MED-293, idem) ou une option Tempo sans plage (MED-236), sinon celle du PDL. Calcul seul : jamais écrit dans pdl.offpeak_hours, pour ne pas
 * se confondre avec une saisie ni survivre à un changement d'offre. Rend toujours la même référence pour
 * les mêmes entrées (dépendances de hooks).
 */
export function effectiveOffpeakHours<T>(
  offpeakConfig: T,
  option?: string | null,
  offer?: OffpeakOffer | null,
): T | typeof TEMPO_DEFAULT_OFFPEAK | Record<string, unknown> {
  if (isZenFlexOffer(offer)) return zenFlexOffpeakHours(offer!) as typeof ZEN_FLEX_DEFAULT_OFFPEAK
  return isTempoOption(offer?.offer_type) || isTempoOffpeakFallback(offpeakConfig, option) ? TEMPO_DEFAULT_OFFPEAK : offpeakConfig
}

/**
 * Grille fixée par le fournisseur (Tempo, ou offre Zen Flex) : saisons et jours cochés entièrement HC
 * du PDL ne s'appliquent pas, comme dans les exports. Une offre à plusieurs périodes choisie l'emporte sur
 * l'option du PDL : une offre HC/HP sur une option Tempo périmée suit les saisons (MED-293).
 */
export function ignoresPdlSeasons(option?: string | null, offer?: OffpeakOffer | null): boolean {
  if (isZenFlexOffer(offer)) return true
  return isTempoOption(hasPeriods(offer) ? offer?.offer_type : option)
}

/**
 * Plages HC à appliquer selon le jour du relevé : plages de la saison à partir de la date de
 * début, sinon (avant cette date, ou saison non saisie) les plages habituelles.
 * Passer le jour de l'API (chaîne AAAA-MM-JJ…) pour que le 1er avril, le 1er novembre et la date
 * de début tombent au jour de Paris, comme dans les exports (backend).
 * ignoreSeasons : offre Tempo, dont les heures creuses ne changent pas avec la saison ni avec
 * les jours cochés entièrement HC (grille fixée par le fournisseur, comme dans les exports).
 */
export function offpeakRangesResolver(
  offpeakConfig?: unknown,
  options: { ignoreSeasons?: boolean } = {},
): (day: Date | string) => OffpeakRange[] {
  const base = parseOffpeakHours(offpeakConfig as Parameters<typeof parseOffpeakHours>[0])
  const seasons = options.ignoreSeasons ? null : parseOffpeakSeasons(offpeakConfig)
  const fullDays = options.ignoreSeasons ? [] : parseFullOffpeakDays(offpeakConfig)
  const allDay: OffpeakRange[] = [{ startHour: 0, startMin: 0, endHour: 24, endMin: 0 }]
  // Plage vide (00:00-00:00, jamais HC) : isOffpeakTime lit une liste vide comme le défaut 22h-6h, alors que
  // des jours cochés sans aucune autre plage veulent dire « HP le reste du temps », comme dans les exports
  const never: OffpeakRange[] = [{ startHour: 0, startMin: 0, endHour: 0, endMin: 0 }]
  const noneOutsideFullDays = (ranges: OffpeakRange[]) => (ranges.length === 0 && fullDays.length > 0 ? never : ranges)
  return (day: Date | string) => {
    const key = dayKey(day)
    // Jour coché entièrement HC : toute la journée est HC, quelle que soit la saison
    if (fullDays.includes(weekdayIndex(key))) return allDay
    if (!seasons) return noneOutsideFullDays(base)
    if (seasons.since && key < seasons.since) return noneOutsideFullDays(base)
    const ranges = seasonOf(key) === 'summer' ? seasons.summer : seasons.winter
    return noneOutsideFullDays(ranges.length > 0 ? ranges : base)
  }
}

/** offpeak_hours d'un PDL, sous ses formats stockés (liste, objet hérité, {ranges, seasons}) */
export type OffpeakConfig = Record<string, string | string[]> | string[] | { ranges?: string[] }

/**
 * Configuration HC du PDL à appliquer au jour donné (AAAA-MM-JJ de l'API, jour de Paris) : plages
 * de la saison (clé « seasons ») à partir de leur date de début, sinon la configuration habituelle,
 * rendue telle quelle (un PDL sans heures creuses saisonnières est donc inchangé). Sert au simulateur,
 * dont le classement par heure entière lit la configuration brute, pas des OffpeakRange.
 */
export function offpeakConfigResolver(offpeakConfig?: OffpeakConfig): (day: string) => OffpeakConfig | undefined {
  const seasons = parseOffpeakSeasons(offpeakConfig)
  if (!seasons || !offpeakConfig || Array.isArray(offpeakConfig)) return () => offpeakConfig
  const raw = (offpeakConfig as Record<string, unknown>)[SEASONS_KEY] as Record<string, unknown>
  const seasonal = (['summer', 'winter'] as const).reduce<Record<string, string[] | null>>((acc, season) => {
    const values = Array.isArray(raw[season]) ? (raw[season] as unknown[]).filter((v): v is string => typeof v === 'string') : []
    acc[season] = parseOffpeakHours(values).length > 0 ? values : null
    return acc
  }, {})
  return (day: string) => {
    if (seasons.since && day < seasons.since) return offpeakConfig
    return seasonal[seasonOf(day)] ?? offpeakConfig
  }
}

/**
 * Parse offpeak hours configuration from PDL
 * Supports both array format ["22:00-06:00"] and legacy object format {"HC": "22h00-06h00"}
 */
export function parseOffpeakHours(offpeakConfig?: string[] | Record<string, string> | Record<string, any>): OffpeakRange[] {
  if (!offpeakConfig) return []

  const ranges: OffpeakRange[] = []

  // Handle array format and object format
  // Also handle nested arrays like {"ranges": ["22:00-06:00"]}
  let rawValues: unknown[]
  if (Array.isArray(offpeakConfig)) {
    rawValues = offpeakConfig
  } else {
    // « seasons » porte les heures creuses saisonnières (cf. parseOffpeakSeasons), pas les plages habituelles
    rawValues = Object.entries(offpeakConfig)
      .filter(([key]) => key !== SEASONS_KEY)
      .flatMap(([, v]) => Array.isArray(v) ? v : [v])
  }
  const rangeStrings: string[] = rawValues.filter((item): item is string => typeof item === 'string' && Boolean(item))

  for (const range of rangeStrings) {
    // Skip if range is not a string (safety check)
    if (typeof range !== 'string') continue

    // Extract time ranges from various formats: "22h30-06h30", "22:00-06:00", "HC (22H00-6H00)", etc.
    // Match: optional text, then first time (HH:MM or HHhMM), separator, then second time.
    // Toutes les plages d'une même chaîne (« HC (2H30-6H30;13H00-15H00) », « 13:00-18:00, 20:00-08:00 ») :
    // les exports les lisent toutes (finditer de tariff.py), la page n'en lisait que la première (revue MED-237)
    for (const match of range.matchAll(/(\d{1,2})[hH:](\d{0,2})\s*-\s*(\d{1,2})[hH:]?(\d{0,2})/g)) {
      const startHour = parseInt(match[1])
      const startMin = match[2] ? parseInt(match[2]) : 0
      const endHour = parseInt(match[3])
      const endMin = match[4] ? parseInt(match[4]) : 0

      ranges.push({ startHour, startMin, endHour, endMin })
    }
  }

  return ranges
}

/** Libellé lisible de plages HC : « 13h-18h et 20h-8h », « 23h30-7h » ; vide sans plage */
export function formatOffpeakRanges(ranges: OffpeakRange[]): string {
  const time = (hour: number, min: number) => `${hour}h${min ? String(min).padStart(2, '0') : ''}`
  const labels = ranges.map(r => `${time(r.startHour, r.startMin)}-${time(r.endHour, r.endMin)}`)
  return labels.length > 1 ? `${labels.slice(0, -1).join(', ')} et ${labels[labels.length - 1]}` : labels.join('')
}

/**
 * Check if a given time (hour:minute) falls within off-peak hours
 */
export function isOffpeakTime(hour: number, minute: number, ranges: OffpeakRange[]): boolean {
  if (ranges.length === 0) {
    // Default: 22h-6h if no config
    return hour >= 22 || hour < 6
  }

  const timeInMinutes = hour * 60 + minute

  for (const range of ranges) {
    const startInMinutes = range.startHour * 60 + range.startMin
    const endInMinutes = range.endHour * 60 + range.endMin

    // Handle ranges that cross midnight (e.g., 22:30-06:30)
    if (startInMinutes > endInMinutes) {
      // Range crosses midnight
      if (timeInMinutes >= startInMinutes || timeInMinutes < endInMinutes) {
        return true
      }
    } else {
      // Normal range within same day
      if (timeInMinutes >= startInMinutes && timeInMinutes < endInMinutes) {
        return true
      }
    }
  }

  return false
}

/**
 * HC d'une heure entière d'après la configuration brute du PDL ({ranges}, liste, objet Enedis, « HC (22H00-6H00) »),
 * lue à l'heure près (minutes ignorées). Sert au simulateur, qui classe par heure entière.
 * Sans plage lisible : 22h-6h. Avec au moins une plage lisible, une heure hors de toutes les plages est
 * HP (heures creuses saisonnières : un hiver en 13h-15h n'a pas de HC la nuit).
 */
export function isOffpeakHourInConfig(hour: number, offpeakConfig?: OffpeakConfig): boolean {
  const defaultOffpeak = hour >= 22 || hour < 6
  if (!offpeakConfig) return defaultOffpeak

  let values: unknown[] = []
  if (Array.isArray(offpeakConfig)) {
    values = offpeakConfig
  } else if (typeof offpeakConfig === 'object') {
    const config = offpeakConfig as Record<string, unknown>
    values = Array.isArray(config.ranges) ? config.ranges : Object.values(config).flat()
  }

  let parsedAny = false
  for (const range of values) {
    if (typeof range !== 'string') continue
    const match = range.match(/(\d{1,2})[hH:]\d{0,2}\s*-\s*(\d{1,2})[hH:]?\d{0,2}/)
    if (!match) continue
    parsedAny = true
    const startHour = parseInt(match[1])
    const endHour = parseInt(match[2])
    // Une plage qui passe minuit (22-6) couvre 22h-23h59 et 0h-5h59
    if (startHour > endHour ? hour >= startHour || hour < endHour : hour >= startHour && hour < endHour) return true
  }
  return parsedAny ? false : defaultOffpeak
}

/**
 * Part du créneau [hour:minute, +durationMinutes[ passée en heures creuses, entre 0 et 1.
 *
 * Une plage HC peut commencer ou finir au milieu d'un créneau de la courbe de charge (contrat en
 * 23h32-5h32 par exemple) : classer tout le créneau d'après son heure de début décale la répartition
 * HC / HP par rapport au compteur. Le créneau est donc réparti au prorata de ses minutes, comme dans
 * les exports (backend). Une plage calée sur le pas donne 0 ou 1, comme isOffpeakTime.
 */
export function offpeakFraction(hour: number, minute: number, durationMinutes: number, ranges: OffpeakRange[]): number {
  const duration = Math.max(1, Math.round(durationMinutes))
  const start = hour * 60 + minute
  let offpeakMinutes = 0
  for (let i = 0; i < duration; i++) {
    const t = (start + i) % 1440
    if (isOffpeakTime(Math.floor(t / 60), t % 60, ranges)) offpeakMinutes++
  }
  return offpeakMinutes / duration
}

/**
 * Check if a given hour is in off-peak (simplified version for hour-only checks)
 */
export function isOffpeakHour(hour: number, offpeakConfig?: string[] | Record<string, string> | Record<string, any>): boolean {
  const ranges = parseOffpeakHours(offpeakConfig)
  return isOffpeakTime(hour, 0, ranges)
}
