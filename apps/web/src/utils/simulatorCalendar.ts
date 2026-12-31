/**
 * Calendrier Tempo du simulateur (MED-264, issue #286).
 *
 * Les jours rouges Tempo servent aussi de proxy aux jours de pointe d'une offre saisonnière (Pointe Mobile
 * d'Enercoop), dont le fournisseur ne publie pas le calendrier : quota par saison, du 1er novembre au 31 mars.
 * L'EJP d'EDF a son propre calendrier publié et n'utilise plus ce proxy (issue #299, utils/ejp.ts).
 */

/** Couleur Tempo associée à un jour du calendrier. */
export type TempoColor = 'BLUE' | 'WHITE' | 'RED'

/** Nombre maximal de jours de pointe retenus pour chaque saison EJP. */
export const EJP_PEAK_DAYS_PER_SEASON = 22

/** Renvoie l'année d'ouverture de la saison EJP du 1er novembre au 31 mars inclus, ou null hors saison. */
export function ejpSeasonOf(day: string): number | null {
  const year = Number(day.slice(0, 4))
  const month = Number(day.slice(5, 7))
  if (month >= 11) return year
  if (month <= 3) return year - 1
  return null
}

/** Retient, pour chaque saison EJP, les maxPerSeason premiers jours rouges distincts présents, par ordre chronologique. */
export function selectEjpPeakDays(
  days: Iterable<string>,
  colorOf: (day: string) => TempoColor | undefined,
  maxPerSeason: number = EJP_PEAK_DAYS_PER_SEASON,
): Set<string> {
  const redDays = Array.from(new Set(days)).filter(day => ejpSeasonOf(day) !== null && colorOf(day) === 'RED').sort()
  const perSeason = new Map<number, number>()
  const peakDays = new Set<string>()
  for (const day of redDays) {
    const season = ejpSeasonOf(day) as number
    const count = perSeason.get(season) ?? 0
    if (count >= maxPerSeason) continue
    perSeason.set(season, count + 1)
    peakDays.add(day)
  }
  return peakDays
}

/** Trie les jours distincts sans couleur et, si seasonOnly est activé, ignore les jours hors saison EJP. */
export function findUncoloredDays(
  days: Iterable<string>,
  colorOf: (day: string) => TempoColor | undefined,
  options: { seasonOnly?: boolean } = {},
): string[] {
  return Array.from(new Set(days))
    .filter(day => !colorOf(day) && (!options.seasonOnly || ejpSeasonOf(day) !== null))
    .sort()
}

/**
 * Journée Tempo (MED-267) : elle va de 6 h à 6 h, heure de Paris, comme l'export Home Assistant
 * (`tempo_info`). Les relevés sont des chaînes à l'heure murale de Paris, horodatées au DÉBUT de
 * l'intervalle : un relevé avant 06:00 appartient au jour Tempo de la veille.
 *
 * Tout se calcule sur la chaîne (date et heure murales, décalage éventuel ignoré) : ni le fuseau
 * du navigateur ni une conversion en UTC n'interviennent, changements d'heure compris.
 */

/** Heure à laquelle commence la journée Tempo. */
export const TEMPO_DAY_START_HOUR = 6

/** Jour civil précédent d'un jour YYYY-MM-DD (arithmétique en UTC pur, indépendante du fuseau). */
function previousDay(day: string): string {
  const year = Number(day.slice(0, 4))
  const month = Number(day.slice(5, 7))
  const date = Number(day.slice(8, 10))
  return new Date(Date.UTC(year, month - 1, date - 1)).toISOString().slice(0, 10)
}

/** Heure murale d'un relevé « YYYY-MM-DD HH:MM:SS » ou « YYYY-MM-DDTHH:MM:SS[±HH:MM] » (0 sans heure). */
function wallHourOf(date: string): number {
  const hour = Number(date.slice(11, 13))
  return Number.isNaN(hour) ? 0 : hour
}

/** Jour Tempo (YYYY-MM-DD) d'un relevé à l'heure murale de Paris : avant 06:00, c'est la veille. */
export function tempoDayOf(date: string): string {
  const day = date.slice(0, 10)
  return wallHourOf(date) < TEMPO_DAY_START_HOUR ? previousDay(day) : day
}

/** Premier jour dont il faut la couleur Tempo pour une période qui commence le startDate : la veille. */
export function tempoColorsFetchStart(startDate: string): string {
  return previousDay(startDate.slice(0, 10))
}

/**
 * Premier jour de couleurs à charger pour une période qui commence le startDate : la veille, ou le 1er novembre
 * si la période s'ouvre en cours de saison. Un quota de jours de pointe par saison se compte depuis ce jour-là.
 */
export function seasonColorsFetchStart(startDate: string): string {
  const eve = tempoColorsFetchStart(startDate)
  const season = ejpSeasonOf(startDate)
  if (season === null) return eve
  const opening = `${season}-11-01`
  return opening < eve ? opening : eve
}

/** Consommation Tempo (kWh) par couleur et plage, et jours Tempo sans couleur (triés). */
export interface TempoAggregate {
  blueHcKwh: number
  blueHpKwh: number
  whiteHcKwh: number
  whiteHpKwh: number
  redHcKwh: number
  redHpKwh: number
  uncoloredDays: string[]
}

/**
 * Répartit les relevés (énergie en Wh) par couleur du jour Tempo et par plage, heures creuses fixes
 * de 22 h à 6 h. Un relevé dont le jour Tempo n'a pas de couleur n'est compté nulle part : son jour
 * rejoint uncoloredDays, ce qui rend l'offre non chiffrable (MED-264). Une seule passe sur points.
 */
export function aggregateTempoConsumption(
  points: Iterable<{ date: string; value: number }>,
  colorOf: (day: string) => TempoColor | undefined,
): TempoAggregate {
  const aggregate: TempoAggregate = {
    blueHcKwh: 0, blueHpKwh: 0, whiteHcKwh: 0, whiteHpKwh: 0, redHcKwh: 0, redHpKwh: 0, uncoloredDays: [],
  }
  const uncolored = new Set<string>()
  for (const point of points) {
    const day = tempoDayOf(point.date)
    const color = colorOf(day)
    if (!color) {
      uncolored.add(day)
      continue
    }
    const hour = wallHourOf(point.date)
    const isHc = hour >= 22 || hour < TEMPO_DAY_START_HOUR
    const kwh = point.value / 1000
    if (color === 'BLUE') {
      if (isHc) aggregate.blueHcKwh += kwh
      else aggregate.blueHpKwh += kwh
    } else if (color === 'WHITE') {
      if (isHc) aggregate.whiteHcKwh += kwh
      else aggregate.whiteHpKwh += kwh
    } else {
      if (isHc) aggregate.redHcKwh += kwh
      else aggregate.redHpKwh += kwh
    }
  }
  aggregate.uncoloredDays = Array.from(uncolored).sort()
  return aggregate
}

/** Prix Tempo d'une offre (€/kWh) ; un prix absent ou nul compte pour zéro. */
export type TempoPrices = Partial<Record<
  'tempo_blue_hc' | 'tempo_blue_hp' | 'tempo_white_hc' | 'tempo_white_hp' | 'tempo_red_hc' | 'tempo_red_hp',
  number | null
>>

/** Coût de l'énergie (€) d'une consommation Tempo agrégée. */
export function tempoEnergyCost(aggregate: TempoAggregate, prices: TempoPrices): number {
  return (
    aggregate.blueHcKwh * (prices.tempo_blue_hc || 0) +
    aggregate.blueHpKwh * (prices.tempo_blue_hp || 0) +
    aggregate.whiteHcKwh * (prices.tempo_white_hc || 0) +
    aggregate.whiteHpKwh * (prices.tempo_white_hp || 0) +
    aggregate.redHcKwh * (prices.tempo_red_hc || 0) +
    aggregate.redHpKwh * (prices.tempo_red_hp || 0)
  )
}
