/**
 * Calendrier Tempo et EJP du simulateur (MED-264, issue #286).
 *
 * L'EJP n'a pas de calendrier publié : les jours rouges Tempo servent de proxy aux jours
 * de pointe, au plus 22 par saison (1er novembre au 31 mars), comme l'EJP d'EDF.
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
